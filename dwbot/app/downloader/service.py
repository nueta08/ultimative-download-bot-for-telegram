import logging
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from yt_dlp import YoutubeDL
from yt_dlp.networking.impersonate import ImpersonateTarget
from yt_dlp.utils import DownloadError, YoutubeDLError

from app.downloader.platforms.direct import DirectFileDownloader
from app.downloader.platforms.spotify import (
    SpotifyDownloader,
)
from app.downloader.platforms.spotify import (
    terminate_active_download_processes as _terminate_active_download_processes,
)
from app.downloader.platforms.tiktok import TikTokPhotoMetadataExtractor
from app.models import DownloadMode, Platform
from app.url_parser import detect_platform

logger = logging.getLogger(__name__)


def terminate_active_download_processes() -> None:
    _terminate_active_download_processes()


class DownloaderService:
    terminate_process = staticmethod(SpotifyDownloader.terminate_process)

    def __init__(
        self,
        cookies_path: Path | None,
        download_dir: Path,
        soundcloud_cookies_path: Path | None = None,
        ytdlp_cls=YoutubeDL,
        download_timeout_seconds: int = 900,
        spotify_progress_interval_seconds: float = 3.0,
        spotify_client_id: str | None = None,
        spotify_client_secret: str | None = None,
        ytdlp_impersonate: str | None = None,
        ytdlp_proxy: str | None = None,
        ytdlp_youtube_clients: list[str] | None = None,
        ytdlp_allow_missing_pot_formats: bool = False,
        ytdlp_socket_timeout: int = 60,
        ytdlp_retries: int = 10,
        ytdlp_fragment_retries: int = 10,
        ytdlp_concurrent_fragments: int = 8,
        ytdlp_http_chunk_size: int = 1048576,
        ffmpeg_low_priority: bool = True,
        ffmpeg_threads: int = 1,
        soundcloud_client_id: str | None = None,
    ) -> None:
        self.cookies_path = cookies_path
        self.soundcloud_cookies_path = soundcloud_cookies_path
        self.download_dir = download_dir
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.ytdlp_cls = ytdlp_cls
        self.ytdlp_impersonate = ytdlp_impersonate
        self.ytdlp_proxy = ytdlp_proxy
        self.ytdlp_youtube_clients = ytdlp_youtube_clients or []
        self.soundcloud_client_id = soundcloud_client_id
        self.ytdlp_allow_missing_pot_formats = ytdlp_allow_missing_pot_formats
        self.ytdlp_socket_timeout = max(1, ytdlp_socket_timeout)
        self.ytdlp_retries = max(1, ytdlp_retries)
        self.ytdlp_fragment_retries = max(1, ytdlp_fragment_retries)
        self.ytdlp_concurrent_fragments = max(1, ytdlp_concurrent_fragments)
        self.ytdlp_http_chunk_size = max(0, ytdlp_http_chunk_size)
        self.ffmpeg_low_priority = ffmpeg_low_priority
        self.ffmpeg_threads = max(1, ffmpeg_threads)
        self.direct_downloader = DirectFileDownloader(download_dir)
        self.spotify_downloader = SpotifyDownloader(
            download_dir=download_dir,
            download_timeout_seconds=download_timeout_seconds,
            progress_interval_seconds=spotify_progress_interval_seconds,
            client_id=spotify_client_id,
            client_secret=spotify_client_secret,
            cookies_path=cookies_path,
            ytdlp_impersonate=ytdlp_impersonate,
            ytdlp_proxy=ytdlp_proxy,
            ytdlp_youtube_clients=self.ytdlp_youtube_clients,
            ytdlp_allow_missing_pot_formats=ytdlp_allow_missing_pot_formats,
            ytdlp_socket_timeout=self.ytdlp_socket_timeout,
            ytdlp_retries=self.ytdlp_retries,
            ytdlp_fragment_retries=self.ytdlp_fragment_retries,
            ytdlp_concurrent_fragments=self.ytdlp_concurrent_fragments,
            ytdlp_http_chunk_size=self.ytdlp_http_chunk_size,
            ffmpeg_low_priority=ffmpeg_low_priority,
            ffmpeg_threads=self.ffmpeg_threads,
            ytdlp_cls=ytdlp_cls,
        )
        self.tiktok_photo_extractor = TikTokPhotoMetadataExtractor()

    def extract_metadata(self, url: str) -> dict[str, Any]:
        platform = detect_platform(url)
        if platform is Platform.TIKTOK:
            try:
                return self.tiktok_photo_extractor.extract_metadata(url)
            except Exception:
                pass

        options = self._metadata_options(url, platform)
        self._log_youtube_cookie_status(url, options)
        try:
            return self._extract_info(url=url, options=options, download=False)
        except DownloadError as exc:
            if platform is not Platform.YOUTUBE or "Requested format is not available" not in str(
                exc
            ):
                raise

        retry_options = dict(options)
        retry_options["format"] = "best"
        retry_options["ignore_no_formats_error"] = True
        logger.warning("Retrying YouTube metadata with relaxed format selection: %s", url)
        return self._extract_info(url=url, options=retry_options, download=False)

    def download(
        self,
        url: str,
        job_id: str,
        mode: DownloadMode,
        format_id: str | None,
        progress_callback: Callable[[int], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        file_urls: list[str] | None = None,
    ) -> Path | list[Path]:
        platform = detect_platform(url)

        if platform is Platform.SPOTIFY:
            return self.spotify_downloader.download(
                url=url,
                job_id=job_id,
                progress_callback=progress_callback,
                should_cancel=should_cancel,
            )

        if mode is DownloadMode.PHOTO and file_urls:
            return self.direct_downloader.download_files(
                urls=file_urls,
                job_id=job_id,
                progress_callback=progress_callback,
                should_cancel=should_cancel,
            )

        if mode is DownloadMode.PHOTO and format_id:
            return self.direct_downloader.download_file(
                url=format_id,
                job_id=job_id,
                progress_callback=progress_callback,
                should_cancel=should_cancel,
            )

        options = self.build_download_options(
            job_id=job_id,
            mode=mode,
            format_id=format_id,
            url=url,
        )
        self._attach_progress_hooks(options, progress_callback, should_cancel)
        self._log_youtube_cookie_status(url, options)

        try:
            self._extract_info(url=url or "", options=options, download=True)
        except DownloadError as exc:
            matches = self._completed_download_matches(job_id)
            if not matches:
                retry_options = self._download_retry_options(
                    exc=exc,
                    options=options,
                    platform=platform,
                    job_id=job_id,
                )
                if retry_options is None:
                    raise

                logger.warning(
                    "Retrying %s download with safer yt-dlp options after error: %s",
                    platform.value if platform else "media",
                    exc,
                )
                self._extract_info(url=url or "", options=retry_options, download=True)
                matches = self._completed_download_matches(job_id)
                if matches:
                    return matches[0]
                raise

            logger.warning(
                "yt-dlp reported a download error, but completed file exists; "
                "continuing with %s",
                matches[0],
            )
            return matches[0]

        matches = self._completed_download_matches(job_id)
        if not matches:
            raise FileNotFoundError(f"downloaded file for job {job_id} was not found")
        return matches[0]

    def _extract_info(self, url: str, options: dict[str, Any], download: bool) -> dict[str, Any]:
        try:
            with self.ytdlp_cls(options) as ydl:
                return ydl.extract_info(url, download=download)
        except YoutubeDLError as exc:
            if not self._impersonate_unavailable(exc) or "impersonate" not in options:
                raise

        retry_options = dict(options)
        retry_options.pop("impersonate", None)
        logger.warning("yt-dlp impersonate unavailable; retrying without it: %s", url)
        with self.ytdlp_cls(retry_options) as ydl:
            return ydl.extract_info(url, download=download)

    def _impersonate_unavailable(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return "impersonate target" in text and "not available" in text

    def _completed_download_matches(self, job_id: str) -> list[Path]:
        candidates = [
            path
            for path in self.download_dir.glob(f"{job_id}.*")
            if self._is_completed_download_file(path)
        ]
        return sorted(
            candidates,
            key=lambda path: (
                path.stem != job_id,
                -path.stat().st_size,
                path.name,
            ),
        )

    def _is_completed_download_file(self, path: Path) -> bool:
        if not path.is_file():
            return False
        if path.suffix.lower() in {".part", ".ytdl", ".tmp", ".temp"}:
            return False
        if ".part" in path.name.lower():
            return False
        try:
            return path.stat().st_size > 0
        except OSError:
            return False

    def _download_retry_options(
        self,
        exc: DownloadError,
        options: dict[str, Any],
        platform: Platform | None,
        job_id: str,
    ) -> dict[str, Any] | None:
        if platform is Platform.YOUTUBE and self._transient_network_error(exc):
            retry_options = dict(options)
            retry_options["socket_timeout"] = max(
                int(retry_options.get("socket_timeout") or 0),
                120,
            )
            retry_options["retries"] = max(
                int(retry_options.get("retries") or 0),
                10,
            )
            retry_options["fragment_retries"] = max(
                int(retry_options.get("fragment_retries") or 0),
                10,
            )
            retry_options["concurrent_fragment_downloads"] = max(
                1,
                min(int(retry_options.get("concurrent_fragment_downloads") or 1), 4),
            )
            if retry_options.get("http_chunk_size"):
                retry_options["http_chunk_size"] = min(
                    int(retry_options["http_chunk_size"]),
                    524288,
                )
            retry_options["continuedl"] = True
            return retry_options

        if platform is Platform.PINTEREST and self._pinterest_range_error(exc):
            self._remove_download_artifacts(job_id)
            retry_options = dict(options)
            self._apply_pinterest_download_safety(retry_options)
            retry_options["hls_use_mpegts"] = True
            retry_options["format"] = "best[protocol^=http][ext=mp4]/best[ext=mp4]/best"
            return retry_options

        return None

    def _pinterest_range_error(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return "conflicting range" in text or "downloaded file is empty" in text

    def _transient_network_error(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return any(
            marker in text
            for marker in (
                "read timed out",
                "read timeout",
                "connection timed out",
                "connection reset",
                "incomplete read",
                "temporarily unavailable",
                "http error 5",
            )
        )

    def _remove_download_artifacts(self, job_id: str) -> None:
        for path in self.download_dir.glob(f"{job_id}*"):
            if not path.is_file():
                continue
            with suppress(OSError):
                path.unlink()

    def _metadata_options(self, url: str, platform: Platform | None) -> dict[str, Any]:
        options = self._base_options(url)
        options["skip_download"] = True
        if platform is Platform.PINTEREST:
            options["format"] = "best"
            options["ignore_no_formats_error"] = True
        return options

    def _attach_progress_hooks(
        self,
        options: dict[str, Any],
        progress_callback: Callable[[int], None] | None,
        should_cancel: Callable[[], bool] | None,
    ) -> None:
        if not progress_callback and not should_cancel:
            return

        def progress_hook(d: dict[str, Any]) -> None:
            if should_cancel and should_cancel():
                raise Exception("Download cancelled by user")

            if progress_callback and d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                downloaded = d.get("downloaded_bytes", 0)
                if total and downloaded:
                    percent = int((downloaded / total) * 70) + 10
                    progress_callback(percent)

        options["progress_hooks"] = [progress_hook]

    def build_download_options(
        self,
        job_id: str,
        mode: DownloadMode,
        format_id: str | None,
        url: str | None = None,
    ) -> dict[str, Any]:
        options = self._base_options(url)
        platform = detect_platform(url or "")
        options["outtmpl"] = str(self.download_dir / f"{job_id}.%(ext)s")
        if mode is DownloadMode.AUDIO:
            options["format"] = "bestaudio/best"
            options["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ]
        elif mode is DownloadMode.VIDEO:
            if platform is Platform.PINTEREST:
                options["format"] = (
                    format_id
                    or "best[protocol^=http][ext=mp4]/best[ext=mp4]/best"
                )
            elif format_id:
                options["format"] = (
                    f"{format_id}/bestvideo+bestaudio/best"
                )
            else:
                options["format"] = "bestvideo+bestaudio/best"
            options["format_sort"] = ["res", "fps", "br", "size"]
            options["format_sort_force"] = True
            options["merge_output_format"] = "mp4"
        else:
            options["format"] = "best"
        if mode in {DownloadMode.AUDIO, DownloadMode.VIDEO}:
            self._apply_ffmpeg_resource_limits(options)
        return options

    def _apply_ffmpeg_resource_limits(self, options: dict[str, Any]) -> None:
        wrapper_path = Path(__file__).resolve().parents[2] / "scripts" / "ffmpeg-low-priority"
        if self.ffmpeg_low_priority and wrapper_path.exists():
            options["ffmpeg_location"] = str(wrapper_path)

        if not self.ffmpeg_threads:
            return

        thread_args = ["-threads", str(self.ffmpeg_threads)]
        postprocessor_args = dict(options.get("postprocessor_args") or {})
        for key in (
            "merger+ffmpeg_o",
            "extractaudio+ffmpeg_o",
            "videoconvertor+ffmpeg_o",
        ):
            postprocessor_args.setdefault(key, thread_args)
        options["postprocessor_args"] = postprocessor_args

    def _base_options(self, url: str | None = None) -> dict[str, Any]:
        platform = detect_platform(url or "")
        youtube_args: dict[str, list[str]] = {
            "remote_components": ["ejs:github"],
        }
        if self.ytdlp_youtube_clients:
            youtube_args["player_client"] = self.ytdlp_youtube_clients
        if self.ytdlp_allow_missing_pot_formats:
            youtube_args["formats"] = ["missing_pot"]

        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "ignoreconfig": True,
            "noplaylist": True,
            "socket_timeout": self.ytdlp_socket_timeout,
            "retries": self.ytdlp_retries,
            "fragment_retries": self.ytdlp_fragment_retries,
            "concurrent_fragment_downloads": self.ytdlp_concurrent_fragments,
            "remote_components": ["ejs:github"],
            "extractor_args": {
                "youtube": youtube_args,
                "tiktok": {
                    "api_hostname": "api16-normal-c-useast1a.tiktokv.com",
                    "app_version": "34.1.2",
                    "manifest_app_version": "2023401020",
                    "aid": "1988",
                },
            },
        }
        if self.soundcloud_client_id:
            options["extractor_args"]["soundcloud"] = {
                "client_id": [self.soundcloud_client_id],
            }
        if self.ytdlp_http_chunk_size:
            options["http_chunk_size"] = self.ytdlp_http_chunk_size
        if platform is Platform.PINTEREST:
            self._apply_pinterest_download_safety(options)
        if self.ytdlp_proxy:
            options["proxy"] = self.ytdlp_proxy
        if platform is Platform.YOUTUBE and self.ytdlp_impersonate:
            options["impersonate"] = ImpersonateTarget.from_str(
                self.ytdlp_impersonate.lower()
            )

        cookiefile = self._cookiefile_for_url(url)
        if cookiefile is not None:
            options["cookiefile"] = str(cookiefile)
        return options

    def _apply_pinterest_download_safety(self, options: dict[str, Any]) -> None:
        options["concurrent_fragment_downloads"] = 1
        options["fragment_retries"] = max(int(options.get("fragment_retries") or 0), 10)
        options["retries"] = max(int(options.get("retries") or 0), 5)
        options["continuedl"] = False
        options["nopart"] = True
        options.pop("http_chunk_size", None)

    def _cookiefile_for_url(self, url: str | None) -> Path | None:
        platform = detect_platform(url) if url else None

        if platform is Platform.SOUNDCLOUD:
            if self.soundcloud_cookies_path and self.soundcloud_cookies_path.exists():
                return self.soundcloud_cookies_path
            return None

        if not self.cookies_path or not self.cookies_path.exists():
            return None
        if platform is Platform.TIKTOK:
            return None

        return self.cookies_path

    def _log_youtube_cookie_status(self, url: str | None, options: dict[str, Any]) -> None:
        if detect_platform(url or "") is not Platform.YOUTUBE:
            return

        cookiefile = options.get("cookiefile")
        if not cookiefile:
            logger.warning("YouTube cookies file is not configured or was not found")
            return

        path = Path(str(cookiefile))
        try:
            size = path.stat().st_size
        except OSError:
            logger.warning("YouTube cookies file is configured but unreadable: %s", path)
            return

        logger.info("Using YouTube cookies file: %s (%s bytes)", path, size)
