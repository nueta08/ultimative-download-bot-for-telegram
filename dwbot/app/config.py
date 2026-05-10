import re
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    bot_token: str | None = Field(default=None, alias="BOT_TOKEN")
    bot_token_2: str | None = Field(default=None, alias="BOT_TOKEN_2")
    bot_token_3: str | None = Field(default=None, alias="BOT_TOKEN_3")
    bot_token_4: str | None = Field(default=None, alias="BOT_TOKEN_4")
    bot_tokens_raw: str | None = Field(default=None, alias="BOT_TOKENS")
    project_root: Path = Field(default=ROOT_DIR, exclude=True)
    bot_api_server: str | None = Field(default=None, alias="BOT_API_SERVER")
    redis_url: str = Field(default="redis://redis:6379/0", alias="REDIS_URL")
    ytdlp_cookies_file: str | None = Field(default=None, alias="YTDLP_COOKIES_FILE")
    ytdlp_impersonate: str | None = Field(default=None, alias="YTDLP_IMPERSONATE")
    ytdlp_proxy: str | None = Field(default=None, alias="YTDLP_PROXY")
    ytdlp_youtube_clients_raw: str = Field(
        default="",
        alias="YTDLP_YOUTUBE_CLIENTS",
    )
    ytdlp_allow_missing_pot_formats: bool = Field(
        default=False,
        alias="YTDLP_ALLOW_MISSING_POT_FORMATS",
    )
    ytdlp_socket_timeout: int = Field(default=60, alias="YTDLP_SOCKET_TIMEOUT")
    ytdlp_retries: int = Field(default=10, alias="YTDLP_RETRIES")
    ytdlp_fragment_retries: int = Field(default=10, alias="YTDLP_FRAGMENT_RETRIES")
    ytdlp_concurrent_fragments: int = Field(default=8, alias="YTDLP_CONCURRENT_FRAGMENTS")
    ytdlp_http_chunk_size: int = Field(default=1048576, alias="YTDLP_HTTP_CHUNK_SIZE")
    ffmpeg_low_priority: bool = Field(default=True, alias="FFMPEG_LOW_PRIORITY")
    ffmpeg_threads: int = Field(default=1, alias="FFMPEG_THREADS")
    download_dir: Path = Field(default=Path("/app/downloads"), alias="DOWNLOAD_DIR")
    max_file_size_mb: int = Field(default=2000, alias="MAX_FILE_SIZE_MB")
    user_cooldown_seconds: int = Field(default=3, alias="USER_COOLDOWN_SECONDS")
    max_active_jobs_per_user: int = Field(default=2, alias="MAX_ACTIVE_JOBS_PER_USER")
    max_queue_size: int = Field(default=200, alias="MAX_QUEUE_SIZE")
    queue_pop_timeout_seconds: int = Field(default=30, alias="QUEUE_POP_TIMEOUT_SECONDS")
    job_cancel_check_interval_seconds: float = Field(
        default=5.0,
        alias="JOB_CANCEL_CHECK_INTERVAL_SECONDS",
    )
    redis_limit_backoff_seconds: int = Field(default=300, alias="REDIS_LIMIT_BACKOFF_SECONDS")
    metadata_timeout_seconds: int = Field(default=30, alias="METADATA_TIMEOUT_SECONDS")
    download_timeout_seconds: int = Field(default=900, alias="DOWNLOAD_TIMEOUT_SECONDS")
    telegram_request_timeout_seconds: int = Field(
        default=120,
        alias="TELEGRAM_REQUEST_TIMEOUT_SECONDS",
    )
    job_ttl_seconds: int = Field(default=3600, alias="JOB_TTL_SECONDS")
    spotify_client_id: str | None = Field(default=None, alias="SPOTIFY_CLIENT_ID")
    spotify_client_secret: str | None = Field(default=None, alias="SPOTIFY_CLIENT_SECRET")
    soundcloud_client_id: str | None = Field(default=None, alias="SOUNDCLOUD_CLIENT_ID")
    soundcloud_cookies_file: str | None = Field(default=None, alias="SOUNDCLOUD_COOKIES_FILE")
    admin_ids_raw: str | None = Field(default=None, alias="ADMIN_IDS")

    @staticmethod
    def _split_tokens(value: str | None) -> list[str]:
        if not value:
            return []
        return [token for token in re.split(r"[\s,;]+", value.strip()) if token]

    @property
    def bot_token_pairs(self) -> list[tuple[str, str]]:
        tokens: list[str] = []
        seen: set[str] = set()
        raw_tokens = [
            self.bot_token,
            self.bot_token_2,
            self.bot_token_3,
            self.bot_token_4,
            *self._split_tokens(self.bot_tokens_raw),
        ]

        for token in raw_tokens:
            if not token or token in seen:
                continue
            seen.add(token)
            tokens.append(token)

        return [(str(index), token) for index, token in enumerate(tokens[:4], start=1)]

    @property
    def bot_token_by_key(self) -> dict[str, str]:
        return dict(self.bot_token_pairs)

    @property
    def ytdlp_youtube_clients(self) -> list[str]:
        return self._split_tokens(self.ytdlp_youtube_clients_raw)

    @property
    def admin_ids(self) -> list[int]:
        ids: list[int] = []
        for token in self._split_tokens(self.admin_ids_raw):
            try:
                ids.append(int(token))
            except ValueError:
                continue
        return ids

    @property
    def primary_bot_token_pair(self) -> tuple[str, str]:
        pairs = self.bot_token_pairs
        if not pairs:
            raise ValueError("Set BOT_TOKEN, BOT_TOKENS, or BOT_TOKEN_2..BOT_TOKEN_4 in .env")
        return pairs[0]

    @property
    def max_file_size_bytes(self) -> int:
        max_file_size_mb = min(self.max_file_size_mb, 2000)
        if not self.bot_api_server:
            max_file_size_mb = min(max_file_size_mb, 50)
        return max_file_size_mb * 1024 * 1024

    @property
    def cookies_path(self) -> Path | None:
        if self.ytdlp_cookies_file:
            path = Path(self.ytdlp_cookies_file).expanduser()
            if not path.is_absolute():
                path = self.project_root / path
            return path

        default_path = self.project_root / "data" / "cookies" / "youtube_cookies.txt"
        if default_path.exists():
            return default_path
        return None

    @property
    def soundcloud_cookies_path(self) -> Path | None:
        if self.soundcloud_cookies_file:
            path = Path(self.soundcloud_cookies_file).expanduser()
            if not path.is_absolute():
                path = self.project_root / path
            return path

        default_path = self.project_root / "data" / "cookies" / "soundcloud_cookies.txt"
        if default_path.exists():
            return default_path
        return None


@lru_cache
def get_settings() -> Settings:
    return Settings()
