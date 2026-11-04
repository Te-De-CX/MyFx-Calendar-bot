from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

from app.constants import BTN


def main_menu(*, is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Persistent dashboard. Layout is deliberate: calendar row, then
    monitoring row, then configuration row, then utility row."""
    rows = [
        [KeyboardButton(text=BTN.TODAY), KeyboardButton(text=BTN.TOMORROW), KeyboardButton(text=BTN.WEEK)],
        [KeyboardButton(text=BTN.ALERTS), KeyboardButton(text=BTN.SESSIONS)],
        [KeyboardButton(text=BTN.DESTINATIONS), KeyboardButton(text=BTN.PREFERENCES)],
        [KeyboardButton(text=BTN.SETTINGS), KeyboardButton(text=BTN.HELP)],
    ]
    if is_admin:
        rows.append([KeyboardButton(text="🛠 Admin")])

    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Choose an option…",
    )


def cancel_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="✖️ Cancel")]],
        resize_keyboard=True,
        is_persistent=True,
    )