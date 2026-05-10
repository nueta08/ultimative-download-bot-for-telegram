import asyncio

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from redis.asyncio import from_url

from app.bot.admin import AdminService
from app.bot.handlers import register_handlers
from app.cache import MetadataCache
from app.config import get_settings
from app.downloader.service import DownloaderService
from app.logging_config import configure_logging
from app.queue.redis_queue import RedisQueue
from app.rate_limit import RateLimiter


def create_bot(token: str, settings) -> Bot:
    if settings.bot_api_server:
        session = AiohttpSession(
            api=TelegramAPIServer.from_base(settings.bot_api_server),
            timeout=settings.telegram_request_timeout_seconds,
        )
    else:
        session = AiohttpSession(timeout=settings.telegram_request_timeout_seconds)
    return Bot(token=token, session=session)


async def main(bot_token_key: str | None = None, bot_token: str | None = None) -> None:
    configure_logging()
    settings = get_settings()
    if bot_token_key is None or bot_token is None:
        bot_token_key, bot_token = settings.primary_bot_token_pair

    redis = from_url(
        settings.redis_url,
        decode_responses=True,
        max_connections=10,
        socket_keepalive=True,
        socket_connect_timeout=5,
        retry_on_timeout=True,
    )

    bot = create_bot(bot_token, settings)

    dispatcher = Dispatcher()
    downloader = DownloaderService(
        settings.cookies_path,
        settings.download_dir,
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
    )
    queue = RedisQueue(redis, settings.job_ttl_seconds)
    rate_limiter = RateLimiter(
        redis,
        cooldown_seconds=settings.user_cooldown_seconds,
        max_active_jobs_per_user=settings.max_active_jobs_per_user,
    )
    metadata_cache = MetadataCache(redis, ttl_seconds=3600)
    admin_service = AdminService(redis, settings.admin_ids)

    dispatcher.include_router(
        register_handlers(
            downloader=downloader,
            queue=queue,
            rate_limiter=rate_limiter,
            metadata_cache=metadata_cache,
            admin_service=admin_service,
            max_queue_size=settings.max_queue_size,
            bot_token_key=bot_token_key,
        )
    )
    await bot.delete_webhook(drop_pending_updates=True)
    await dispatcher.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
