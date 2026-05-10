from app.models import DownloadMode, MediaOption

MAX_VIDEO_OPTIONS = 12
MAX_VIDEO_FILE_SIZE_BYTES = 2000 * 1024 * 1024
SOCIAL_VIDEO_PLATFORMS = ("tiktok", "instagram", "pinterest")
NON_PHOTO_PLATFORMS = ("youtube", "youtu.be", "rutube", "soundcloud")


def bytes_to_label(value: int | None) -> str | None:
    if value is None:
        return None
    return f"{value / 1024 / 1024:.1f} MB"


def _to_int(value: object) -> int | None:
    try:
        if value is None:
            return None
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _to_float(value: object) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _format_fps(value: object) -> str | None:
    fps = _to_float(value)
    if fps is None or fps <= 0:
        return None
    if fps.is_integer():
        return f"{int(fps)}fps"
    return f"{fps:.2f}fps"


def _filesize(fmt: dict) -> int | None:
    return _to_int(fmt.get("filesize") or fmt.get("filesize_approx"))


def _looks_like_social_video(info: dict) -> bool:
    return _looks_like_any_source(info, SOCIAL_VIDEO_PLATFORMS)


def _looks_like_non_photo_source(info: dict) -> bool:
    return _looks_like_any_source(info, NON_PHOTO_PLATFORMS)


def _looks_like_any_source(info: dict, needles: tuple[str, ...]) -> bool:
    source_values = [
        info.get("extractor"),
        info.get("extractor_key"),
        info.get("webpage_url"),
        info.get("original_url"),
    ]
    text = " ".join(str(value).lower() for value in source_values if value)
    return any(needle in text for needle in needles)


def _fps_from_text(value: object) -> float | None:
    if value is None:
        return None

    import re

    match = re.search(r"(?<!\d)(\d+(?:\.\d+)?)\s*fps\b", str(value), flags=re.IGNORECASE)
    if match is None:
        return None
    return _to_float(match.group(1))


def _fps(fmt: dict, info: dict) -> float | None:
    candidates = (
        fmt.get("fps"),
        fmt.get("frame_rate"),
        fmt.get("framerate"),
        info.get("fps"),
        info.get("frame_rate"),
        info.get("framerate"),
    )
    for candidate in candidates:
        fps = _to_float(candidate)
        if fps is not None and fps > 0:
            return fps

    text_candidates = (
        fmt.get("format_note"),
        fmt.get("format"),
        fmt.get("resolution"),
        info.get("format_note"),
        info.get("format"),
        info.get("resolution"),
    )
    for candidate in text_candidates:
        fps = _fps_from_text(candidate)
        if fps is not None and fps > 0:
            return fps

    if _looks_like_social_video(info):
        return 30.0
    return None


def _best_audio_bitrate(info: dict) -> float:
    bitrates = []
    for fmt in info.get("formats", []):
        if fmt.get("acodec") in {None, "none"}:
            continue
        if fmt.get("vcodec") not in {None, "none"}:
            continue
        bitrate = _to_float(fmt.get("abr") or fmt.get("tbr"))
        if bitrate is not None:
            bitrates.append(bitrate)
    return max(bitrates, default=0.0)


def _size_for_label(fmt: dict, info: dict) -> tuple[int | None, bool]:
    size = _filesize(fmt)
    if size is not None:
        return size, False

    duration = _to_float(fmt.get("duration") or info.get("duration"))
    bitrate = _to_float(fmt.get("tbr") or fmt.get("vbr"))
    if duration is None or duration <= 0 or bitrate is None or bitrate <= 0:
        return None, False

    if fmt.get("acodec") in {None, "none"}:
        bitrate += _best_audio_bitrate(info)

    estimated_size = int(duration * bitrate * 1000 / 8)
    return estimated_size, True


def _size_label(size: int | None, estimated: bool = False) -> str | None:
    label = bytes_to_label(size)
    if label is None:
        return None
    return label


def _is_video_format(fmt: dict) -> bool:
    return _to_int(fmt.get("height")) is not None and fmt.get("vcodec") not in {None, "none"}


def _is_downloadable_video_format(fmt: dict) -> bool:
    if not _is_video_format(fmt):
        return False
    if not fmt.get("url"):
        return False
    return str(fmt.get("protocol") or "").lower() not in {"mhtml", "images"}


def _video_quality_key(
    fmt: dict,
    info: dict,
) -> tuple[int, float, int, int, float, int, int, float, float]:
    height = _to_int(fmt.get("height")) or 0
    fps = _fps(fmt, info) or 0.0
    has_audio = 0 if fmt.get("acodec") in {None, "none"} else 1
    mp4_container = 1 if fmt.get("ext") == "mp4" else 0
    bitrate = _to_float(fmt.get("tbr") or fmt.get("vbr")) or 0.0
    filesize = _filesize(fmt) or 0
    width = _to_int(fmt.get("width")) or 0
    quality = _to_float(fmt.get("quality")) or 0.0
    preference = _to_float(fmt.get("source_preference")) or 0.0
    return (
        height,
        fps,
        has_audio,
        mp4_container,
        bitrate,
        filesize,
        width,
        quality,
        preference,
    )


def _video_label(
    fmt: dict,
    info: dict,
    height: int | None,
    size: int | None,
    estimated: bool = False,
) -> str:
    parts = [f"MP4 {height}p" if height else "MP4"]
    fps_label = _format_fps(_fps(fmt, info))
    if fps_label is not None:
        parts.append(fps_label)
    size_label = _size_label(size, estimated=estimated)
    if size_label is not None:
        parts.append(size_label)
    return " · ".join(parts)


def _build_video_options(info: dict) -> list[MediaOption]:
    best_by_height: dict[int, tuple[dict, int | None, bool]] = {}
    for fmt in info.get("formats", []):
        if not _is_downloadable_video_format(fmt):
            continue
        height = _to_int(fmt.get("height"))
        if height is None:
            continue
        size, estimated = _size_for_label(fmt, info)
        if size is not None and size > MAX_VIDEO_FILE_SIZE_BYTES:
            continue

        current = best_by_height.get(height)
        current_fmt = current[0] if current else None
        if current_fmt is None or _video_quality_key(fmt, info) > _video_quality_key(
            current_fmt,
            info,
        ):
            best_by_height[height] = (fmt, size, estimated)

    options: list[MediaOption] = []
    best_formats = sorted(best_by_height.items(), key=lambda item: item[0], reverse=True)
    for height, (fmt, size, estimated) in best_formats:
        raw_format_id = str(fmt["format_id"])
        format_id = raw_format_id
        if fmt.get("acodec") in {None, "none"}:
            format_id = f"{raw_format_id}+bestaudio/best"

        options.append(
            MediaOption(
                option_id=f"video:{raw_format_id}",
                label=_video_label(fmt, info, height, size, estimated=estimated),
                mode=DownloadMode.VIDEO,
                format_id=format_id,
                ext=fmt.get("ext"),
                height=height,
                fps=_fps(fmt, info),
                filesize=size,
            )
        )
        if len(options) >= MAX_VIDEO_OPTIONS:
            break

    return options


def _has_top_level_video(info: dict) -> bool:
    if info.get("is_live"):
        return False
    if info.get("ext") == "mp4" and info.get("url"):
        return True
    return info.get("vcodec") not in {None, "none"} and bool(info.get("url"))


def _is_top_level_image(info: dict) -> bool:
    if _looks_like_non_photo_source(info):
        return False
    ext = str(info.get("ext") or "").lower()
    return ext in {"jpg", "jpeg", "png", "webp"} and bool(info.get("url"))


def _has_audio_format(info: dict) -> bool:
    if info.get("audio_url"):
        return True
    return any(fmt.get("acodec") not in {None, "none"} for fmt in info.get("formats", []))


def _image_ext_from_url(url: str) -> str | None:
    clean_url = url.split("?", 1)[0].lower()
    for ext in ("jpg", "jpeg", "png", "webp"):
        if clean_url.endswith(f".{ext}"):
            return ext
    return None


def _best_thumbnail_url(info: dict) -> str | None:
    if _looks_like_non_photo_source(info):
        return None

    thumbnails = [
        thumbnail
        for thumbnail in info.get("thumbnails", [])
        if thumbnail.get("url") and _image_ext_from_url(str(thumbnail["url"]))
    ]
    if thumbnails:
        best = max(
            thumbnails,
            key=lambda thumbnail: (thumbnail.get("width") or 0) * (thumbnail.get("height") or 0),
        )
        return str(best["url"])

    thumbnail_url = info.get("thumbnail")
    if thumbnail_url and _image_ext_from_url(str(thumbnail_url)):
        return str(thumbnail_url)
    return None


def _tiktok_image_urls(info: dict) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()

    for image in info.get("images", []):
        image_url = image.get("url")
        if not image_url:
            continue
        image_url = str(image_url)
        if image_url in seen:
            continue
        seen.add(image_url)
        urls.append(image_url)

    return urls


def build_media_options(info: dict) -> list[MediaOption]:
    tiktok_image_urls = _tiktok_image_urls(info)
    if tiktok_image_urls:
        image_count = len(tiktok_image_urls)
        first_ext = _image_ext_from_url(tiktok_image_urls[0])
        options = [
            MediaOption(
                option_id="photo:all",
                label=f"Фото · {image_count} шт.",
                mode=DownloadMode.PHOTO,
                file_urls=tiktok_image_urls,
                ext=first_ext,
            )
        ]
        if info.get("audio_url"):
            options.append(MediaOption(option_id="audio:mp3", label="MP3", mode=DownloadMode.AUDIO))
        return options

    options = _build_video_options(info)

    if not options and _has_top_level_video(info):
        size, estimated = _size_for_label(info, info)
        if size is not None and size > MAX_VIDEO_FILE_SIZE_BYTES:
            options.append(MediaOption(option_id="audio:mp3", label="MP3", mode=DownloadMode.AUDIO))
            return options
        height = _to_int(info.get("height"))
        size_label = _size_label(size, estimated=estimated)
        label = _video_label(info, info, height, size, estimated=estimated)
        if not height and size_label is None and _fps(info, info) is None:
            label = "MP4"
        options.append(
            MediaOption(
                option_id="video:best",
                label=label,
                mode=DownloadMode.VIDEO,
                format_id=None,
                ext=info.get("ext"),
                height=height,
                fps=_fps(info, info),
                filesize=size,
            )
        )

    if not options and _is_top_level_image(info):
        size = _to_int(info.get("filesize") or info.get("filesize_approx"))
        ext = str(info.get("ext") or "").lower()
        label_parts = ["Фото"]
        size_label = _size_label(size)
        if size_label is not None:
            label_parts.append(size_label)
        options.append(
            MediaOption(
                option_id="photo:best",
                label=" · ".join(label_parts),
                mode=DownloadMode.PHOTO,
                format_id=None,
                ext=ext,
                filesize=size,
            )
        )
        return options

    if not options:
        thumbnail_url = _best_thumbnail_url(info)
        if thumbnail_url is not None:
            options.append(
                MediaOption(
                    option_id="photo:best",
                    label="Фото",
                    mode=DownloadMode.PHOTO,
                    format_id=thumbnail_url,
                    ext=_image_ext_from_url(thumbnail_url),
                )
            )
            return options

    if options or _has_audio_format(info):
        options.append(MediaOption(option_id="audio:mp3", label="MP3", mode=DownloadMode.AUDIO))
    return options
