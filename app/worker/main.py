import asyncio
import logging
import re
import signal
import time
from contextlib import suppress
from pathlib import Path

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramEntityTooLarge
from aiogram.types import FSInputFile, InputMediaPhoto
from redis.asyncio import from_url
from redis.exceptions import ResponseError

from app.config import get_settings
from app.downloader.service import DownloaderService, terminate_active_download_processes
from app.logging_config import configure_logging
from app.models import DownloadJob, JobStatus
from app.queue.redis_queue import RedisQueue
from app.rate_limit import RateLimiter

logger = logging.getLogger(__name__)
_JOB_CANCEL_CHECK_INTERVAL_SECONDS = 5.0


def shutdown_signal_handler(signum, frame) -> None:
    terminate_active_download_processes()
    raise KeyboardInterrupt


def user_error_message(job: DownloadJob, error: Exception) -> str:
    if isinstance(error, TelegramEntityTooLarge):
        return (
            "Файл слишком большой для отправки через Telegram. "
            "Выбери меньшее качество или скачай MP3."
        )
    if "spotify rate limit" in str(error).lower():
        return (
            "Spotify временно ограничил запросы на скачивание. "
            "Попробуй позже или отправь ссылку на этот трек из YouTube/SoundCloud."
        )
    if "spotify download timeout" in str(error).lower():
        return (
            "Spotify слишком долго отвечает. "
            "Попробуй позже или отправь ссылку на этот трек из YouTube/SoundCloud."
        )
    return (
        "Не получилось скачать этот файл. "
        "Ссылка может быть недоступна, требовать авторизацию или превышать лимиты."
    )


def create_bot(token: str, settings) -> Bot:
    if settings.bot_api_server:
        session = AiohttpSession(
            api=TelegramAPIServer.from_base(settings.bot_api_server),
            timeout=settings.telegram_request_timeout_seconds,
        )
    else:
        session = AiohttpSession(timeout=settings.telegram_request_timeout_seconds)
    return Bot(token=token, session=session)


_FILENAME_INVALID_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def _sanitize_filename_component(value: str) -> str:
    cleaned = _FILENAME_INVALID_RE.sub("_", value).strip().strip(".")
    return cleaned[:120]


def _build_display_filename(job: DownloadJob, suffix: str) -> str | None:
    if not job.title:
        return None
    title = _sanitize_filename_component(job.title)
    if not title:
        return None
    if job.uploader:
        uploader = _sanitize_filename_component(job.uploader)
        if uploader and uploader.lower() not in title.lower():
            return f"{uploader} - {title}{suffix}"
    return f"{title}{suffix}"


async def send_file(bot: Bot, job: DownloadJob, path: Path) -> None:
    reply_to = job.user_message_id or job.message_id
    suffix = path.suffix.lower()
    display_name = _build_display_filename(job, suffix)
    file = FSInputFile(path, filename=display_name) if display_name else FSInputFile(path)

    if suffix == ".mp3":
        await bot.send_audio(
            job.chat_id,
            file,
            title=job.title,
            performer=job.uploader,
            reply_to_message_id=reply_to,
        )
    elif suffix in {".mp4", ".mov", ".avi", ".mkv"}:
        await bot.send_video(
            job.chat_id,
            file,
            reply_to_message_id=reply_to,
            supports_streaming=True,
        )
    elif suffix in {".jpg", ".jpeg", ".png", ".webp"}:
        await bot.send_photo(job.chat_id, file, reply_to_message_id=reply_to)
    else:
        await bot.send_document(job.chat_id, file, reply_to_message_id=reply_to)


async def send_files(bot: Bot, job: DownloadJob, paths: list[Path]) -> None:
    if len(paths) == 1:
        await send_file(bot, job, paths[0])
        return

    reply_to = job.user_message_id or job.message_id
    image_paths = [
        path
        for path in paths
        if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
    ]
    if len(image_paths) != len(paths):
        for path in paths:
            await send_file(bot, job, path)
        return

    for index in range(0, len(image_paths), 10):
        chunk = image_paths[index : index + 10]
        media = [InputMediaPhoto(media=FSInputFile(path)) for path in chunk]
        await bot.send_media_group(
            job.chat_id,
            media=media,
            reply_to_message_id=reply_to if index == 0 else None,
        )


async def update_progress(bot: Bot, job: DownloadJob, progress: int) -> None:
    if job.progress_message_id is None:
        return
    with suppress(Exception):
        await bot.edit_message_text(
            f"⏳ Загрузка: {progress}%",
            chat_id=job.chat_id,
            message_id=job.progress_message_id,
        )


async def process_job(
    job: DownloadJob,
    bot: Bot,
    queue: RedisQueue,
    downloader: DownloaderService,
    limiter: RateLimiter,
    max_file_size_bytes: int,
) -> None:
    await queue.set_status(job.job_id, JobStatus.RUNNING)
    start_time = time.time()
    await update_progress(bot, job, 5)
    downloaded_paths: list[Path] = []
    try:
        import queue as thread_queue
        progress_queue: thread_queue.Queue[int] = thread_queue.Queue()
        last_progress = [5]
        cancelled = [False]
        download_completed = [False]
        next_cancel_check_at = [0.0]

        def progress_callback(percent: int) -> None:
            if percent - last_progress[0] >= 10:
                last_progress[0] = percent
                progress_queue.put(percent)

        def should_cancel() -> bool:
            return cancelled[0]

        async def progress_updater():
            while True:
                # Проверяем, не отменена ли задача
                now = time.monotonic()
                if now >= next_cancel_check_at[0]:
                    next_cancel_check_at[0] = now + _JOB_CANCEL_CHECK_INTERVAL_SECONDS
                    status = await queue.get_status(job.job_id)
                    if status == JobStatus.FAILED:
                        cancelled[0] = True
                        break

                try:
                    percent = progress_queue.get_nowait()
                    await update_progress(bot, job, percent)
                except thread_queue.Empty:
                    await asyncio.sleep(1.0)
                    if progress_queue.empty() and download_completed[0]:
                        break

        updater_task = asyncio.create_task(progress_updater())

        try:
            download_result = await asyncio.to_thread(
                downloader.download,
                job.url,
                job.job_id,
                job.mode,
                job.format_id,
                progress_callback=progress_callback,
                should_cancel=should_cancel,
                file_urls=job.file_urls,
            )
            downloaded_paths = (
                [download_result] if isinstance(download_result, Path) else download_result
            )
            download_completed[0] = True
        except Exception as e:
            download_completed[0] = True
            if "cancelled by user" in str(e).lower():
                if job.progress_message_id:
                    with suppress(Exception):
                        await bot.edit_message_text(
                            "Задача отменена.",
                            chat_id=job.chat_id,
                            message_id=job.progress_message_id,
                        )
                return
            raise

        await asyncio.sleep(0.5)
        updater_task.cancel()
        with suppress(asyncio.CancelledError):
            await updater_task

        # Если задача была отменена во время скачивания
        if cancelled[0]:
            for path in downloaded_paths:
                if path.exists():
                    path.unlink()
            if job.progress_message_id:
                with suppress(Exception):
                    await bot.edit_message_text(
                        "Задача отменена.",
                        chat_id=job.chat_id,
                        message_id=job.progress_message_id,
                    )
            return

        await update_progress(bot, job, 85)

        # Проверка размера файла
        for downloaded_path in downloaded_paths:
            file_size = downloaded_path.stat().st_size
            if file_size > max_file_size_bytes:
                size_mb = file_size / 1024 / 1024
                max_mb = max_file_size_bytes / 1024 / 1024
                if max_file_size_bytes <= 50 * 1024 * 1024:
                    error_msg = (
                        f"Файл слишком большой ({size_mb:.1f} МБ). "
                        "Сейчас бот работает через обычный Telegram API с лимитом 50 МБ. "
                        "Чтобы отправлять файлы до 2000 МБ, запусти локальный Bot API "
                        "и укажи BOT_API_SERVER в .env."
                    )
                else:
                    error_msg = (
                        f"Файл слишком большой ({size_mb:.1f} МБ). "
                        f"Telegram ограничивает размер до {max_mb:.0f} МБ. "
                        "Выбери меньшее качество."
                    )
                if job.progress_message_id:
                    with suppress(Exception):
                        await bot.edit_message_text(
                            error_msg, chat_id=job.chat_id, message_id=job.progress_message_id
                        )
                else:
                    await bot.send_message(
                        job.chat_id,
                        error_msg,
                        reply_to_message_id=job.user_message_id or job.message_id,
                    )
                await queue.set_status(job.job_id, JobStatus.FAILED)
                return

        await send_files(bot, job, downloaded_paths)

        # Удаляем файл сразу после успешной отправки
        for downloaded_path in downloaded_paths:
            if downloaded_path.exists():
                downloaded_path.unlink()
        downloaded_paths = []  # Помечаем как удалённые

        await update_progress(bot, job, 100)
        if job.progress_message_id:
            with suppress(Exception):
                await bot.delete_message(job.chat_id, job.progress_message_id)
        duration = time.time() - start_time
        logger.info(
            "Job %s completed in %.2fs (platform: %s, mode: %s)",
            job.job_id,
            duration,
            job.platform.value,
            job.mode.value,
        )
        await queue.set_status(job.job_id, JobStatus.COMPLETED)
    except Exception as exc:
        logger.exception("job failed: %s", job.job_id)
        error_text = user_error_message(job, exc)
        if job.progress_message_id:
            with suppress(Exception):
                await bot.edit_message_text(
                    error_text, chat_id=job.chat_id, message_id=job.progress_message_id
                )
        else:
            await bot.send_message(
                job.chat_id,
                error_text,
                reply_to_message_id=job.user_message_id or job.message_id,
            )
        await queue.set_status(job.job_id, JobStatus.FAILED)
    finally:
        await limiter.release_job(job.user_id)
        # Удаляем файл только если он ещё не был удалён после успешной отправки
        for downloaded_path in downloaded_paths:
            if downloaded_path.exists():
                downloaded_path.unlink()


async def main() -> None:
    configure_logging()
    signal.signal(signal.SIGINT, shutdown_signal_handler)
    signal.signal(signal.SIGTERM, shutdown_signal_handler)
    settings = get_settings()
    global _JOB_CANCEL_CHECK_INTERVAL_SECONDS
    _JOB_CANCEL_CHECK_INTERVAL_SECONDS = max(1.0, settings.job_cancel_check_interval_seconds)
    redis = from_url(
        settings.redis_url,
        decode_responses=True,
        max_connections=10,
        socket_keepalive=True,
        socket_connect_timeout=5,
        retry_on_timeout=True,
    )

    queue = RedisQueue(redis, settings.job_ttl_seconds)
    downloader = DownloaderService(
        settings.cookies_path,
        settings.download_dir,
        soundcloud_cookies_path=settings.soundcloud_cookies_path,
        download_timeout_seconds=settings.download_timeout_seconds,
        spotify_client_id=settings.spotify_client_id,
        spotify_client_secret=settings.spotify_client_secret,
        ytdlp_impersonate=settings.ytdlp_impersonate,
        ytdlp_proxy=settings.ytdlp_proxy,
        ytdlp_youtube_clients=settings.ytdlp_youtube_clients,
        ytdlp_allow_missing_pot_formats=settings.ytdlp_allow_missing_pot_formats,
        ytdlp_socket_timeout=settings.ytdlp_socket_timeout,
        ytdlp_retries=settings.ytdlp_retries,
        ytdlp_fragment_retries=settings.ytdlp_fragment_retries,
        ytdlp_concurrent_fragments=settings.ytdlp_concurrent_fragments,
        ytdlp_http_chunk_size=settings.ytdlp_http_chunk_size,
        ffmpeg_low_priority=settings.ffmpeg_low_priority,
        ffmpeg_threads=settings.ffmpeg_threads,
        soundcloud_client_id=settings.soundcloud_client_id,
    )
    limiter = RateLimiter(
        redis,
        cooldown_seconds=settings.user_cooldown_seconds,
        max_active_jobs_per_user=settings.max_active_jobs_per_user,
    )
    bot_tokens = settings.bot_token_by_key
    primary_bot_token_key, _primary_bot_token = settings.primary_bot_token_pair
    bots: dict[str, Bot] = {}

    def bot_for_job(job: DownloadJob) -> Bot:
        token_key = job.bot_token_key or primary_bot_token_key
        token = bot_tokens.get(token_key)
        if token is None:
            raise RuntimeError(f"unknown bot token key: {token_key}")
        if token_key not in bots:
            bots[token_key] = create_bot(token, settings)
        return bots[token_key]

    try:
        while True:
            try:
                job = await queue.pop(timeout_seconds=settings.queue_pop_timeout_seconds)
            except ResponseError as exc:
                if "max requests limit exceeded" not in str(exc).lower():
                    raise
                logger.error(
                    "Redis request limit exceeded; worker sleeps for %ss before retrying",
                    settings.redis_limit_backoff_seconds,
                )
                await asyncio.sleep(settings.redis_limit_backoff_seconds)
                continue
            if job is None:
                continue
            await process_job(
                job,
                bot_for_job(job),
                queue,
                downloader,
                limiter,
                settings.max_file_size_bytes,
            )
    finally:
        for bot in bots.values():
            await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
