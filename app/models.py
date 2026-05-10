from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Platform(StrEnum):
    TIKTOK = "tiktok"
    INSTAGRAM = "instagram"
    YOUTUBE = "youtube"
    RUTUBE = "rutube"
    PINTEREST = "pinterest"
    SOUNDCLOUD = "soundcloud"
    SPOTIFY = "spotify"


class DownloadMode(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"
    PHOTO = "photo"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class MediaOption(BaseModel):
    model_config = ConfigDict(frozen=True)

    option_id: str
    label: str
    mode: DownloadMode
    format_id: str | None = None
    file_urls: list[str] = Field(default_factory=list)
    ext: str | None = None
    height: int | None = None
    fps: float | None = None
    filesize: int | None = None


class MediaSelection(BaseModel):
    model_config = ConfigDict(frozen=True)

    selection_id: str
    url: str
    platform: Platform
    options: list[MediaOption]
    user_message_id: int | None = None
    title: str | None = None
    uploader: str | None = None


class DownloadJob(BaseModel):
    model_config = ConfigDict(frozen=True)

    job_id: str
    bot_token_key: str | None = None
    user_id: int
    chat_id: int
    message_id: int
    url: str
    platform: Platform
    mode: DownloadMode
    format_id: str | None = None
    file_urls: list[str] = Field(default_factory=list)
    progress_message_id: int | None = None
    user_message_id: int | None = None
    title: str | None = None
    uploader: str | None = None
