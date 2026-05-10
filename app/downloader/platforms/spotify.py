import base64
import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from yt_dlp import YoutubeDL
from yt_dlp.networking.impersonate import ImpersonateTarget
from yt_dlp.utils import DownloadError, YoutubeDLError

logger = logging.getLogger(__name__)

_ACTIVE_DOWNLOAD_PROCESSES: set[subprocess.Popen] = set()
_ACTIVE_DOWNLOAD_PROCESSES_LOCK = threading.Lock()
_SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
_SPOTIFY_TRACK_URL = "https://api.spotify.com/v1/tracks/{track_id}"
_SPOTIFY_TRACK_ID_RE = re.compile(r"^[A-Za-z0-9]{22}$")
_UNSAFE_FILENAME_CHARS_RE = re.compile(r'[\\/:*?"<>|\n\r\t]+')


@dataclass(frozen=True)
class SpotifyTrack:
    name: str
    artists: list[str]

    @property
    def search_query(self) -> str:
        artist_text = " ".join(self.artists)
        return f"{artist_text} {self.name} audio".strip()

    @property
    def filename_stem(self) -> str:
        artist_text = ", ".join(self.artists)
        return safe_filename(f"{artist_text} - {self.name}")


def safe_filename(value: str, max_length: int = 120) -> str:
    value = _UNSAFE_FILENAME_CHARS_RE.sub(" ", value)
    value = " ".join(value.split()).strip(" .")
    if not value:
        return "Spotify track"
    return value[:max_length].rstrip(" .")


def terminate_active_download_processes() -> None:
    with _ACTIVE_DOWNLOAD_PROCESSES_LOCK:
        processes = list(_ACTIVE_DOWNLOAD_PROCESSES)

    for process in processes:
        SpotifyDownloader.terminate_process(process)


class SpotifyDownloader:
    def __init__(
        self,
        download_dir: Path,
        download_timeout_seconds: int,
        progress_interval_seconds: float,
        client_id: str | None = None,
        client_secret: str | None = None,
        cookies_path: Path | None = None,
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
        ytdlp_cls=YoutubeDL,
    ) -> None:
        self.download_dir = download_dir
        self.download_timeout_seconds = download_timeout_seconds
        self.progress_interval_seconds = progress_interval_seconds
        self.client_id = client_id
        self.client_secret = client_secret
        self.cookies_path = cookies_path
        self.ytdlp_impersonate = ytdlp_impersonate
        self.ytdlp_proxy = ytdlp_proxy
        self.ytdlp_youtube_clients = ytdlp_youtube_clients or []
        self.ytdlp_allow_missing_pot_formats = ytdlp_allow_missing_pot_formats
        self.ytdlp_socket_timeout = max(1, ytdlp_socket_timeout)
        self.ytdlp_retries = max(1, ytdlp_retries)
        self.ytdlp_fragment_retries = max(1, ytdlp_fragment_retries)
        self.ytdlp_concurrent_fragments = max(1, ytdlp_concurrent_fragments)
        self.ytdlp_http_chunk_size = max(0, ytdlp_http_chunk_size)
        self.ffmpeg_low_priority = ffmpeg_low_priority
        self.ffmpeg_threads = max(1, ffmpeg_threads)
        self.ytdlp_cls = ytdlp_cls

    def download(
        self,
        url: str,
        job_id: str,
        progress_callback: Callable[[int], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> Path:
        self.download_dir.mkdir(parents=True, exist_ok=True)
        output_template = str(self.download_dir / job_id)
        track = self._fetch_track_or_none(url)

        if progress_callback:
            progress_callback(20)

        command = self._build_spotdl_command(url, output_template)

        logger.info(
            "Spotify credentials: ID=%s, Secret=%s",
            bool(self.client_id),
            bool(self.client_secret),
        )
        logger.info("Spotdl command: %s", self._redacted_command(command))
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            start_new_session=os.name != "nt",
        )
        output_lines: list[str] = []
        output_lock = threading.Lock()
        output_reader = self._start_output_reader(process, output_lines, output_lock)
        with _ACTIVE_DOWNLOAD_PROCESSES_LOCK:
            _ACTIVE_DOWNLOAD_PROCESSES.add(process)

        try:
            started_at = time.monotonic()
            next_progress_at = started_at + self.progress_interval_seconds
            progress = 20

            while True:
                if should_cancel and should_cancel():
                    self._terminate_process(process)
                    raise Exception("Download cancelled by user")

                output_text = self._joined_process_output(output_lines, output_lock)
                if self._rate_limited(output_text):
                    self._terminate_process(process)
                    raise Exception("Spotify rate limit: try again later")

                return_code = process.poll()
                if return_code is not None:
                    break

                now = time.monotonic()
                elapsed = now - started_at
                if elapsed > self.download_timeout_seconds:
                    self._terminate_process(process)
                    raise Exception(f"Spotify download timeout: {output_text}")

                if progress_callback and now >= next_progress_at:
                    next_progress = min(
                        75,
                        20 + int((elapsed / self.download_timeout_seconds) * 55),
                    )
                    if next_progress > progress:
                        progress = next_progress
                        progress_callback(progress)
                    next_progress_at = now + self.progress_interval_seconds

                time.sleep(0.5)

            output_reader.join(timeout=1)
            output_text = self._joined_process_output(output_lines, output_lock)

            if self._rate_limited(output_text):
                raise Exception("Spotify rate limit: try again later")

            if return_code != 0:
                if self._can_fallback_to_ytdlp(output_text):
                    return self._download_track_via_ytdlp_search(
                        url=url,
                        job_id=job_id,
                        track=track,
                        progress_callback=progress_callback,
                        should_cancel=should_cancel,
                    )
                raise Exception(f"spotdl failed: {output_text or 'unknown error'}")

            if progress_callback:
                progress_callback(80)
        finally:
            with _ACTIVE_DOWNLOAD_PROCESSES_LOCK:
                _ACTIVE_DOWNLOAD_PROCESSES.discard(process)

        matches = sorted(self.download_dir.glob(f"{job_id}.*"))
        if not matches:
            raise FileNotFoundError(f"Spotify download failed for job {job_id}")

        return self._rename_to_track_name(matches[0], track)

    def _build_spotdl_command(self, url: str, output_template: str) -> list[str]:
        command = [
            sys.executable,
            "-m",
            "spotdl",
            "download",
            url,
            "--output",
            output_template,
            "--format",
            "mp3",
            "--bitrate",
            "320k",
            "--headless",
            "--max-retries",
            "1",
            "--threads",
            "1",
        ]
        if self.client_id and self.client_secret:
            command.extend(
                [
                    "--client-id",
                    self.client_id,
                    "--client-secret",
                    self.client_secret,
                ]
            )
        if self.cookies_path and self.cookies_path.exists():
            command.extend(["--cookie-file", str(self.cookies_path)])
        return command

    def _redacted_command(self, command: list[str]) -> list[str]:
        redacted = list(command)
        for index, value in enumerate(redacted[:-1]):
            if value in {"--client-id", "--client-secret"}:
                redacted[index + 1] = "***"
        return redacted

    def _spotify_genres_bug(self, output_text: str) -> bool:
        return "keyerror" in output_text.lower() and "genres" in output_text.lower()

    def _spotdl_missing(self, output_text: str) -> bool:
        text = output_text.lower()
        return "no module named spotdl" in text or "no module named 'spotdl'" in text

    def _can_fallback_to_ytdlp(self, output_text: str) -> bool:
        return self._spotify_genres_bug(output_text) or self._spotdl_missing(output_text)

    def _download_track_via_ytdlp_search(
        self,
        url: str,
        job_id: str,
        track: SpotifyTrack | None = None,
        progress_callback: Callable[[int], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> Path:
        track = track or self._fetch_track(url)
        search_count = 5
        logger.warning(
            "spotdl failed; retrying Spotify track with yt-dlp search%s: %s",
            search_count,
            track.search_query,
        )

        options = self._fallback_ytdlp_options(job_id)
        search_options = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "noplaylist": True,
            "socket_timeout": self.ytdlp_socket_timeout,
            "retries": self.ytdlp_retries,
            "fragment_retries": self.ytdlp_fragment_retries,
            "extract_flat": "in_playlist",
        }
        if progress_callback or should_cancel:
            options["progress_hooks"] = [
                self._build_ytdlp_progress_hook(progress_callback, should_cancel)
            ]

        if progress_callback:
            progress_callback(25)

        with self.ytdlp_cls(search_options) as ydl:
            search_info = ydl.extract_info(
                f"ytsearch{search_count}:{track.search_query}",
                download=False,
            )

        entries = list((search_info or {}).get("entries") or [])
        if not entries:
            raise FileNotFoundError(
                f"Spotify fallback search found no results for {track.search_query}"
            )

        last_error: Exception | None = None
        for entry in entries:
            candidate_url = self._entry_url(entry)
            if not candidate_url:
                continue
            try:
                self._download_ytdlp_candidate(candidate_url, options)
                break
            except DownloadError as exc:
                last_error = exc
                logger.warning("Spotify fallback candidate failed: %s", candidate_url)
        else:
            if last_error is not None:
                raise last_error
            raise FileNotFoundError(
                "Spotify fallback search did not contain downloadable URLs "
                f"for {track.search_query}"
            )

        matches = sorted(self.download_dir.glob(f"{job_id}.*"))
        if not matches:
            raise FileNotFoundError(f"Spotify fallback download failed for job {job_id}")

        if progress_callback:
            progress_callback(80)
        return self._rename_to_track_name(matches[0], track)

    def _download_ytdlp_candidate(self, url: str, options: dict) -> None:
        try:
            with self.ytdlp_cls(options) as ydl:
                ydl.extract_info(url, download=True)
            return
        except YoutubeDLError as exc:
            if not self._impersonate_unavailable(exc) or "impersonate" not in options:
                raise

        retry_options = dict(options)
        retry_options.pop("impersonate", None)
        logger.warning("yt-dlp impersonate unavailable; retrying Spotify fallback without it")
        with self.ytdlp_cls(retry_options) as ydl:
            ydl.extract_info(url, download=True)

    def _impersonate_unavailable(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return "impersonate target" in text and "not available" in text

    def _fallback_ytdlp_options(self, job_id: str) -> dict:
        youtube_args: dict[str, list[str]] = {
            "remote_components": ["ejs:github"],
        }
        if self.ytdlp_youtube_clients:
            youtube_args["player_client"] = self.ytdlp_youtube_clients
        if self.ytdlp_allow_missing_pot_formats:
            youtube_args["formats"] = ["missing_pot"]

        options = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "noplaylist": True,
            "socket_timeout": self.ytdlp_socket_timeout,
            "retries": self.ytdlp_retries,
            "fragment_retries": self.ytdlp_fragment_retries,
            "concurrent_fragment_downloads": self.ytdlp_concurrent_fragments,
            "remote_components": ["ejs:github"],
            "extractor_args": {
                "youtube": youtube_args,
            },
            "outtmpl": str(self.download_dir / f"{job_id}.%(ext)s"),
            "format": "bestaudio/best",
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "320",
                }
            ],
        }
        if self.ytdlp_http_chunk_size:
            options["http_chunk_size"] = self.ytdlp_http_chunk_size
        if self.ytdlp_proxy:
            options["proxy"] = self.ytdlp_proxy
        self._apply_ffmpeg_resource_limits(options)
        if self.cookies_path and self.cookies_path.exists():
            options["cookiefile"] = str(self.cookies_path)
        if self.ytdlp_impersonate:
            options["impersonate"] = ImpersonateTarget.from_str(
                self.ytdlp_impersonate.lower()
            )
        return options

    def _apply_ffmpeg_resource_limits(self, options: dict) -> None:
        wrapper_path = Path(__file__).resolve().parents[3] / "scripts" / "ffmpeg-low-priority"
        if self.ffmpeg_low_priority and wrapper_path.exists():
            options["ffmpeg_location"] = str(wrapper_path)

        if not self.ffmpeg_threads:
            return

        thread_args = ["-threads", str(self.ffmpeg_threads)]
        postprocessor_args = dict(options.get("postprocessor_args") or {})
        postprocessor_args.setdefault("extractaudio+ffmpeg_o", thread_args)
        options["postprocessor_args"] = postprocessor_args

    def _entry_url(self, entry: dict) -> str | None:
        url = entry.get("url") or entry.get("webpage_url")
        if not url:
            video_id = entry.get("id")
            if video_id:
                return f"https://www.youtube.com/watch?v={video_id}"
            return None
        url = str(url)
        if url.startswith("http://") or url.startswith("https://"):
            return url
        return f"https://www.youtube.com/watch?v={url}"

    def _build_ytdlp_progress_hook(
        self,
        progress_callback: Callable[[int], None] | None,
        should_cancel: Callable[[], bool] | None,
    ) -> Callable[[dict], None]:
        def progress_hook(d: dict) -> None:
            if should_cancel and should_cancel():
                raise Exception("Download cancelled by user")

            if progress_callback and d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                downloaded = d.get("downloaded_bytes", 0)
                if total and downloaded:
                    percent = int((downloaded / total) * 55) + 25
                    progress_callback(percent)

        return progress_hook

    def _fetch_track(self, url: str) -> SpotifyTrack:
        track_id = self._track_id_from_url(url)
        token = self._fetch_access_token()
        request = Request(
            _SPOTIFY_TRACK_URL.format(track_id=track_id),
            headers={"Authorization": f"Bearer {token}"},
        )
        with urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))

        artists = [
            str(artist["name"])
            for artist in data.get("artists", [])
            if artist.get("name")
        ]
        name = data.get("name")
        if not name or not artists:
            raise ValueError("Spotify track metadata is incomplete")
        return SpotifyTrack(name=str(name), artists=artists)

    def _fetch_track_or_none(self, url: str) -> SpotifyTrack | None:
        try:
            return self._fetch_track(url)
        except Exception as exc:
            logger.warning("Could not fetch Spotify track metadata for filename: %s", exc)
            return None

    def _fetch_access_token(self) -> str:
        if not self.client_id or not self.client_secret:
            raise ValueError("Spotify credentials are required for fallback metadata lookup")

        credentials = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        request = Request(
            _SPOTIFY_TOKEN_URL,
            data=urlencode({"grant_type": "client_credentials"}).encode(),
            headers={
                "Authorization": f"Basic {credentials}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        with urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))

        token = data.get("access_token")
        if not token:
            raise ValueError("Spotify access token response is missing access_token")
        return str(token)

    def _track_id_from_url(self, url: str) -> str:
        parsed = urlparse(url)
        path_parts = [part for part in parsed.path.split("/") if part]
        if (
            len(path_parts) >= 2
            and path_parts[0] == "track"
            and _SPOTIFY_TRACK_ID_RE.fullmatch(path_parts[1])
        ):
            return path_parts[1]
        raise ValueError("Spotify fallback only supports track URLs")

    def _rename_to_track_name(self, path: Path, track: SpotifyTrack | None) -> Path:
        if track is None:
            return path

        target = self._unique_path(path.with_name(f"{track.filename_stem}{path.suffix}"))
        if target == path:
            return path

        path.rename(target)
        return target

    def _unique_path(self, path: Path) -> Path:
        if not path.exists():
            return path

        for index in range(2, 100):
            candidate = path.with_name(f"{path.stem} ({index}){path.suffix}")
            if not candidate.exists():
                return candidate

        return path.with_name(f"{path.stem} ({int(time.time())}){path.suffix}")

    def _start_output_reader(
        self,
        process: subprocess.Popen,
        output_lines: list[str],
        output_lock: threading.Lock,
    ) -> threading.Thread:
        def read_output() -> None:
            if process.stdout is None:
                return
            for line in process.stdout:
                with output_lock:
                    output_lines.append(line)

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        return reader

    def _joined_process_output(
        self,
        output_lines: list[str],
        output_lock: threading.Lock,
    ) -> str:
        with output_lock:
            text = "".join(output_lines).strip()
        if not text:
            return ""
        return text[-4000:]

    def _rate_limited(self, output_text: str) -> bool:
        return "rate/request limit" in output_text.lower()

    def _terminate_process(self, process: subprocess.Popen) -> None:
        self.terminate_process(process)

    @staticmethod
    def terminate_process(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return

        try:
            if os.name != "nt" and getattr(process, "pid", None):
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except (OSError, ProcessLookupError):
                    process.terminate()
            else:
                process.terminate()

            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if os.name != "nt" and getattr(process, "pid", None):
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except (OSError, ProcessLookupError):
                        process.kill()
                else:
                    process.kill()
                process.wait(timeout=5)
        except ProcessLookupError:
            return
