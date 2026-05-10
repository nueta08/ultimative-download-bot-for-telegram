import html
import json
import re
from typing import Any
from urllib.request import Request, urlopen

_TIKTOK_UNIVERSAL_DATA_RE = re.compile(
    r'<script[^>]+id=["\']__UNIVERSAL_DATA_FOR_REHYDRATION__["\'][^>]*>(.*?)</script>',
    re.DOTALL,
)
_TIKTOK_SIGI_STATE_RE = re.compile(
    r'<script[^>]+id=["\']SIGI_STATE["\'][^>]*>(.*?)</script>',
    re.DOTALL,
)
_TIKTOK_WEB_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


class TikTokPhotoMetadataExtractor:
    def extract_metadata(self, url: str) -> dict[str, Any]:
        request = Request(url, headers=_TIKTOK_WEB_HEADERS)
        with urlopen(request, timeout=30) as response:
            webpage_url = response.geturl()
            html_text = response.read().decode("utf-8", "replace")

        data = self._extract_json_state(html_text)
        item = self._find_photo_item(data)
        if item is None:
            raise ValueError("TikTok photo post metadata was not found")

        image_post = item["imagePost"]
        images: list[dict[str, str]] = []
        seen_urls: set[str] = set()
        for image in image_post.get("images", []):
            image_url = self._first_image_url(image)
            if image_url is None or image_url in seen_urls:
                continue
            seen_urls.add(image_url)
            images.append({"url": image_url})

        if not images:
            raise ValueError("TikTok photo post does not contain downloadable images")

        title = str(item.get("desc") or item.get("id") or "TikTok photo")
        thumbnail = self._first_image_url(image_post.get("cover", {})) or images[0]["url"]
        return {
            "id": str(item.get("id") or ""),
            "title": title,
            "description": str(item.get("desc") or ""),
            "extractor_key": "TikTok",
            "webpage_url": webpage_url,
            "thumbnail": thumbnail,
            "images": images,
        }

    def _extract_json_state(self, html_text: str) -> dict[str, Any]:
        for pattern in (_TIKTOK_UNIVERSAL_DATA_RE, _TIKTOK_SIGI_STATE_RE):
            match = pattern.search(html_text)
            if match is None:
                continue
            return json.loads(html.unescape(match.group(1)))
        raise ValueError("TikTok page JSON state was not found")

    def _find_photo_item(self, value: Any) -> dict[str, Any] | None:
        if isinstance(value, dict):
            image_post = value.get("imagePost")
            if isinstance(image_post, dict) and isinstance(image_post.get("images"), list):
                return value
            for child in value.values():
                item = self._find_photo_item(child)
                if item is not None:
                    return item
        elif isinstance(value, list):
            for child in value:
                item = self._find_photo_item(child)
                if item is not None:
                    return item
        return None

    def _first_image_url(self, image: Any) -> str | None:
        if not isinstance(image, dict):
            return None

        image_url = image.get("imageURL")
        if isinstance(image_url, dict):
            url_list = image_url.get("urlList")
            if isinstance(url_list, list):
                for url in url_list:
                    if url:
                        return str(url)

        url_list = image.get("urlList")
        if isinstance(url_list, list):
            for url in url_list:
                if url:
                    return str(url)

        url = image.get("url")
        if url:
            return str(url)
        return None
