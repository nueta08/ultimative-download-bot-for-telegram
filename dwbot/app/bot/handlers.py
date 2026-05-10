import asyncio
import logging
from contextlib import suppress
from uuid import uuid4

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app.bot.keyboards import build_options_keyboard
from app.downloader.formats import build_media_options
from app.models import DownloadJob, MediaOption, MediaSelection, Platform
from app.rate_limit import RateLimitDecision
from app.url_parser import extract_first_supported_url

logger = logging.getLogger(__name__)


def build_unsupported_message() -> str:
    return (
        "Отправь ссылку на TikTok, Instagram, YouTube, RuTube, Pinterest, SoundCloud "
        "или Spotify, и я подготовлю варианты скачивания."
    )


def option_from_callback(callback_data: str) -> str | None:
    prefix = "select:"
    if not callback_data.startswith(prefix):
        return None
    return callback_data.removeprefix(prefix)


def find_option(options: list[MediaOption], option_id: str) -> MediaOption | None:
    return next((option for option in options if option.option_id == option_id), None)


def build_keyboard_options(selection_id: str, options: list[MediaOption]) -> list[MediaOption]:
    return [
        option.model_copy(update={"option_id": f"{selection_id}:{index}"})
        for index, option in enumerate(options)
    ]


def resolve_option_by_callback(
    options: list[MediaOption],
    callback_option_id: str,
) -> MediaOption | None:
    if not callback_option_id.isdigit():
        return None
    index = int(callback_option_id)
    if index < 0 or index >= len(options):
        return None
    return options[index]


def create_job(
    bot_token_key: str,
    user_id: int,
    chat_id: int,
    message_id: int,
    url: str,
    platform: Platform,
    option: MediaOption,
    progress_message_id: int | None = None,
    user_message_id: int | None = None,
    title: str | None = None,
    uploader: str | None = None,
) -> DownloadJob:
    return DownloadJob(
        job_id=uuid4().hex,
        bot_token_key=bot_token_key,
        user_id=user_id,
        chat_id=chat_id,
        message_id=message_id,
        url=url,
        platform=platform,
        mode=option.mode,
        format_id=option.format_id,
        file_urls=option.file_urls,
        progress_message_id=progress_message_id,
        user_message_id=user_message_id,
        title=title,
        uploader=uploader,
    )


def _extract_title(info: dict) -> str | None:
    for key in ("track", "title", "fulltitle"):
        value = info.get(key)
        if value:
            return str(value).strip() or None
    return None


def _extract_uploader(info: dict) -> str | None:
    for key in ("artist", "creator", "uploader", "channel"):
        value = info.get(key)
        if value:
            return str(value).strip() or None
    return None


def register_handlers(
    downloader,
    queue,
    rate_limiter,
    metadata_cache,
    admin_service,
    max_queue_size: int,
    bot_token_key: str = "1",
) -> Router:
    router = Router()

    async def _ensure_admin(message: Message) -> bool:
        if message.from_user is None:
            await message.answer("Не удалось определить пользователя.")
            return False
        if not await admin_service.is_admin(message.from_user.id):
            await message.answer("Команда доступна только администраторам.")
            return False
        return True

    def _parse_admin_target(message: Message) -> int | None:
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2:
            return None
        try:
            return int(parts[1].strip())
        except ValueError:
            return None

    @router.message(Command("stop"))
    async def handle_stop(message: Message) -> None:
        if message.from_user is None:
            await message.answer("Не удалось определить пользователя.")
            return

        await admin_service.track_user(message.from_user.id)
        cancelled_count = await queue.cancel_user_jobs(message.from_user.id)
        if cancelled_count > 0:
            await message.answer("Все активные задачи остановлены.")
        else:
            await message.answer("У тебя нет активных задач.")

    @router.message(Command("users"))
    async def handle_users(message: Message) -> None:
        if not await _ensure_admin(message):
            return
        total = await admin_service.count_users()
        await message.answer(f"Пользователей бота: {total}")

    @router.message(Command("admins"))
    async def handle_admins(message: Message) -> None:
        if not await _ensure_admin(message):
            return
        config_admins, dynamic_admins = await admin_service.list_admins()
        lines = ["Администраторы бота:"]
        if config_admins:
            lines.append("Из конфига: " + ", ".join(str(uid) for uid in config_admins))
        else:
            lines.append("Из конфига: —")
        if dynamic_admins:
            lines.append("Назначены через бота: " + ", ".join(str(uid) for uid in dynamic_admins))
        else:
            lines.append("Назначены через бота: —")
        await message.answer("\n".join(lines))

    @router.message(Command("addadmin"))
    async def handle_add_admin(message: Message) -> None:
        if not await _ensure_admin(message):
            return
        target = _parse_admin_target(message)
        if target is None:
            await message.answer("Использование: /addadmin <user_id>")
            return
        added = await admin_service.add_admin(target)
        if added:
            await message.answer(f"Пользователь {target} назначен администратором.")
        else:
            await message.answer(f"Пользователь {target} уже администратор.")

    @router.message(Command("removeadmin"))
    async def handle_remove_admin(message: Message) -> None:
        if not await _ensure_admin(message):
            return
        target = _parse_admin_target(message)
        if target is None:
            await message.answer("Использование: /removeadmin <user_id>")
            return
        removed, is_config = await admin_service.remove_admin(target)
        if is_config:
            await message.answer(
                f"Пользователь {target} задан в конфиге — снимите его в ADMIN_IDS."
            )
        elif removed:
            await message.answer(f"Пользователь {target} больше не администратор.")
        else:
            await message.answer(f"Пользователь {target} не был администратором.")

    @router.message()
    async def handle_message(message: Message) -> None:
        if message.from_user is None:
            await message.answer("Не удалось определить пользователя.")
            return

        await admin_service.track_user(message.from_user.id)
        parsed = extract_first_supported_url(message.text or "")
        if parsed is None:
            await message.answer(build_unsupported_message())
            return

        if parsed.platform is Platform.SPOTIFY:
            cooldown = await rate_limiter.check_user(message.from_user.id)
            if cooldown is RateLimitDecision.COOLDOWN:
                await message.answer("Слишком часто. Подожди немного и отправь ссылку снова.")
                return

            queue_size = await queue.size()
            if queue_size >= max_queue_size:
                await message.answer("Очередь переполнена. Попробуй позже.")
                return

            progress_msg = await message.answer("Скачиваю из Spotify...")

            spotify_option = MediaOption(
                option_id="spotify_audio",
                label="MP3 320kbps",
                mode="audio",
                format_id=None,
                ext="mp3",
            )

            job = create_job(
                bot_token_key=bot_token_key,
                user_id=message.from_user.id,
                chat_id=message.chat.id,
                message_id=message.message_id,
                url=parsed.url,
                platform=parsed.platform,
                option=spotify_option,
                progress_message_id=progress_msg.message_id,
                user_message_id=message.message_id,
            )

            await queue.enqueue(job)
            return

        cooldown = await rate_limiter.check_user(message.from_user.id)
        if cooldown is RateLimitDecision.COOLDOWN:
            await message.answer("Слишком часто. Подожди немного и отправь ссылку снова.")
            return

        analyzing_msg = None
        try:
            # Проверяем кэш метаданных
            cached_info = await metadata_cache.get(parsed.url)
            if cached_info:
                info = cached_info
                logger.info("metadata cache hit for %s", parsed.url)
            else:
                analyzing_msg = await message.answer("🔍 Анализирую ссылку...")
                info = await asyncio.to_thread(downloader.extract_metadata, parsed.url)
                await metadata_cache.set(parsed.url, info)
                logger.info(
                    "metadata extracted for %s with %s formats",
                    parsed.url,
                    len(info.get("formats") or []),
                )
        except Exception as e:
            logger.exception("failed to extract metadata for %s", parsed.url)
            error_msg = str(e)
            if "Sign in to confirm" in error_msg or "not a bot" in error_msg:
                reply = "YouTube требует авторизацию. Администратор должен обновить cookies."
            elif "Only images are available" in error_msg or "storyboard" in error_msg:
                reply = (
                    "Это видео недоступно для скачивания "
                    "(возможно, удалено или содержит только превью)."
                )
            elif "DRM protected" in error_msg:
                reply = (
                    "Этот трек защищён DRM (например, SoundCloud Go+) "
                    "и недоступен для скачивания."
                )
            else:
                reply = (
                    "Не удалось прочитать ссылку. "
                    "Контент может быть недоступен или требовать cookies."
                )
            if analyzing_msg is not None:
                with suppress(Exception):
                    await analyzing_msg.edit_text(reply)
            else:
                await message.answer(reply)
            return

        options = build_media_options(info)
        logger.info(
            "built %s media options for %s: %s",
            len(options),
            parsed.url,
            [option.label for option in options],
        )
        if not options:
            reply = (
                "Не нашёл доступные MP4/MP3 форматы. "
                "Для YouTube чаще всего нужны свежие cookies."
            )
            if analyzing_msg is not None:
                with suppress(Exception):
                    await analyzing_msg.edit_text(reply)
            else:
                await message.answer(reply)
            return

        selection_id = uuid4().hex
        await queue.save_selection(
            MediaSelection(
                selection_id=selection_id,
                url=parsed.url,
                platform=parsed.platform,
                options=options,
                user_message_id=message.message_id,
                title=_extract_title(info),
                uploader=_extract_uploader(info),
            )
        )
        keyboard = build_options_keyboard(build_keyboard_options(selection_id, options))
        if analyzing_msg is not None:
            with suppress(Exception):
                await analyzing_msg.edit_text(
                    "Выбери формат скачивания:",
                    reply_markup=keyboard,
                )
                return
        await message.answer("Выбери формат скачивания:", reply_markup=keyboard)

    @router.callback_query()
    async def handle_callback(callback: CallbackQuery) -> None:
        option_id = option_from_callback(callback.data or "")
        if option_id is None:
            await callback.answer("Неизвестное действие", show_alert=True)
            return

        selection_id, _, callback_option_id = option_id.partition(":")
        selection = await queue.get_selection(selection_id)
        if selection is None:
            await callback.answer("Выбор устарел. Отправь ссылку еще раз.", show_alert=True)
            return

        option = resolve_option_by_callback(selection.options, callback_option_id)
        if option is None:
            await callback.answer("Формат больше недоступен.", show_alert=True)
            return
        if callback.from_user is None or callback.message is None:
            await callback.answer("Не удалось определить чат.", show_alert=True)
            return

        active = await rate_limiter.check_active_jobs(callback.from_user.id)
        if active is RateLimitDecision.TOO_MANY_ACTIVE_JOBS:
            await callback.answer(
                "У тебя уже есть активные задачи. Подожди завершения.",
                show_alert=True,
            )
            return
        if await queue.size() >= max_queue_size:
            await callback.answer("Очередь переполнена. Попробуй позже.", show_alert=True)
            return

        await callback.message.edit_text("⏳ Загрузка: 0%")
        job = create_job(
            bot_token_key=bot_token_key,
            user_id=callback.from_user.id,
            chat_id=callback.message.chat.id,
            message_id=callback.message.message_id,
            url=selection.url,
            platform=selection.platform,
            option=option,
            progress_message_id=callback.message.message_id,
            user_message_id=selection.user_message_id,
            title=selection.title,
            uploader=selection.uploader,
        )
        await rate_limiter.reserve_job(callback.from_user.id)
        await queue.enqueue(job)
        await queue.delete_selection(selection_id)
        await callback.answer()

    return router
