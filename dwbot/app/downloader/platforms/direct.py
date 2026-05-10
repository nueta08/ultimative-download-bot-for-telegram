from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

_DIRECT_DOWNLOAD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Referer": "https://www.tiktok.com/",
}


class DirectFileDownloader:
    def __init__(self, download_dir: Path) -> None:
        self.download_dir = download_dir

    def download_file(
        self,
        url: str,
        job_id: str,
        progress_callback: Callable[[int], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> Path:
        return self.download_files(
            urls=[url],
            job_id=job_id,
            progress_callback=progress_callback,
            should_cancel=should_cancel,
        )[0]

    def download_files(
        self,
        urls: list[str],
        job_id: str,
        progress_callback: Callable[[int], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> list[Path]:
        self.download_dir.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []

        try:
            total_files = len(urls)
            for index, file_url in enumerate(urls):
                if should_cancel and should_cancel():
                    raise Exception("Download cancelled by user")

                suffix = self._suffix_from_url(file_url)
                output_path = (
                    self.download_dir / f"{job_id}{suffix}"
                    if total_files == 1
                    else self.download_dir / f"{job_id}-{index + 1:02d}{suffix}"
                )
                request = Request(file_url, headers=_DIRECT_DOWNLOAD_HEADERS)

                with urlopen(request, timeout=60) as response:
                    total = response.headers.get("Content-Length")
                    total_bytes = int(total) if total and total.isdigit() else None
                    downloaded = 0
                    with output_path.open("wb") as output:
                        while True:
                            if should_cancel and should_cancel():
                                raise Exception("Download cancelled by user")
                            chunk = response.read(1024 * 64)
                            if not chunk:
                                break
                            output.write(chunk)
                            downloaded += len(chunk)
                            if progress_callback and total_bytes:
                                file_fraction = (index + (downloaded / total_bytes)) / total_files
                                percent = int(file_fraction * 70) + 10
                                progress_callback(percent)

                paths.append(output_path)
                if progress_callback:
                    progress_callback(int(((index + 1) / total_files) * 70) + 10)
        except Exception:
            for path in paths:
                if path.exists():
                    path.unlink()
            raise

        return paths

    def _suffix_from_url(self, url: str) -> str:
        suffix = Path(urlparse(url).path).suffix.lower()
        if suffix in {".jpg", ".jpeg", ".png", ".webp"}:
            return suffix
        return ".jpg"
