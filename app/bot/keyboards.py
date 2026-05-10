from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.models import MediaOption


def build_options_keyboard(options: list[MediaOption]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=option.label, callback_data=f"select:{option.option_id}")]
        for option in options
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)
