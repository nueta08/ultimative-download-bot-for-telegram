import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from app.models import Platform

URL_RE = re.compile(r"https?://[^\s<>()]+")
TRAILING_PUNCTUATION = ".,;:!?)\"]}"
_SOUNDCLOUD_TRACKING_PARAMS = frozenset(
    {"si", "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "ref"}
)


@dataclass(frozen=True)
class SupportedUrl:
    url: str
    platform: Platform


def detect_platform(url: str) -> Platform | None:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host in {"youtu.be", "youtube.com", "m.youtube.com", "music.youtube.com"}:
        return Platform.YOUTUBE
    if host == "rutube.ru" or host.endswith(".rutube.ru"):
        return Platform.RUTUBE
    if host in {"tiktok.com", "vm.tiktok.com", "vt.tiktok.com"} or host.endswith(".tiktok.com"):
        return Platform.TIKTOK
    if host in {"instagram.com", "m.instagram.com"} or host.endswith(".instagram.com"):
        return Platform.INSTAGRAM
    if host == "pin.it" or host == "pinterest.com" or host.endswith(".pinterest.com"):
        return Platform.PINTEREST
    if host == "soundcloud.com" or host.endswith(".soundcloud.com"):
        return Platform.SOUNDCLOUD
    if host in {"spotify.com", "spotify.link", "spotify.app.link"} or host.endswith(
        ".spotify.com"
    ):
        return Platform.SPOTIFY
    return None


def clean_url(raw_url: str) -> str:
    trimmed = raw_url.rstrip(TRAILING_PUNCTUATION)
    if detect_platform(trimmed) is Platform.SOUNDCLOUD:
        return _strip_soundcloud_tracking(trimmed)
    return trimmed


def _strip_soundcloud_tracking(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.query:
        return url
    kept = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in _SOUNDCLOUD_TRACKING_PARAMS
    ]
    return urlunparse(parsed._replace(query=urlencode(kept)))


def extract_first_supported_url(text: str) -> SupportedUrl | None:
    for match in URL_RE.finditer(text):
        url = clean_url(match.group(0))
        platform = detect_platform(url)
        if platform is not None:
            return SupportedUrl(url=url, platform=platform)
    return None
