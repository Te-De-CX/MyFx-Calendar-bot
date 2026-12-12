from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import BTN, DIVIDER, MAIN_MENU_TEXTS, TIMEZONE_PRESETS
from app.db.models import User
from app.keyboards.reply import main_menu

router = Router(name="settings")


class SettingsForm(StatesGroup):
    typing_timezone = State()


# ------------------------------------------------------------ keyboards
def _tz_menu_kb() -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(TIMEZONE_PRESETS), 2):
        pair = TIMEZONE_PRESETS[i:i + 2]
        rows.append([
            InlineKeyboardButton(text=label, callback_data=f"tz:set:{iana}")
            for iana, label in pair
        ])
    rows.append([InlineKeyboardButton(
        text="✍️ Type a timezone",
        callback_data="tz:manual",
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _tz_back_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⬅️ Back to timezone list", callback_data="tz:back"),
    ]])


def _settings_body(tz_name: str) -> str:
    return (
        "⚙️ <b>SETTINGS</b>\n\n"
        f"🌍 <b>Timezone</b>\n   <code>{tz_name}</code>\n\n"
        "All alert and calendar times are rendered in this timezone.\n\n"
        f"{DIVIDER}\n\n"
        "Tap a timezone below to change it, or type any IANA timezone."
    )


# ------------------------------------------------------------ handlers
@router.message(F.text == BTN.SETTINGS)
async def settings_home(
    message: Message, user: User, state: FSMContext,
) -> None:
    await state.clear()
    await message.answer(
        _settings_body(user.timezone),
        reply_markup=_tz_menu_kb(),
    )


@router.callback_query(F.data.startswith("tz:set:"))
async def set_timezone(
    call: CallbackQuery, session: AsyncSession, user: User, state: FSMContext,
) -> None:
    await state.clear()
    tz_name = call.data.split(":", 2)[2]

    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        await call.answer("Invalid timezone", show_alert=True)
        return

    if user.timezone == tz_name:
        await call.answer("Already set to this timezone")
        return

    user.timezone = tz_name
    await session.commit()
    await call.answer(f"Timezone set to {tz_name}")

    try:
        await call.message.edit_text(
            _settings_body(tz_name),
            reply_markup=_tz_menu_kb(),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data == "tz:manual")
async def prompt_manual_timezone(
    call: CallbackQuery, state: FSMContext, user: User,
) -> None:
    await state.set_state(SettingsForm.typing_timezone)
    await call.answer()
    try:
        await call.message.edit_text(
            "✍️ <b>Custom timezone</b>\n\n"
            f"Current: <code>{user.timezone}</code>\n\n"
            "Send your IANA timezone name, for example:\n\n"
            "<code>Africa/Lagos</code>\n"
            "<code>Europe/London</code>\n"
            "<code>America/New_York</code>\n\n"
            "Or tap below to go back.",
            reply_markup=_tz_back_kb(),
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "tz:back")
async def back_to_settings(
    call: CallbackQuery, user: User, state: FSMContext,
) -> None:
    await state.clear()
    await call.answer()
    try:
        await call.message.edit_text(
            _settings_body(user.timezone),
            reply_markup=_tz_menu_kb(),
        )
    except TelegramBadRequest:
        pass


@router.message(SettingsForm.typing_timezone, F.text.in_(MAIN_MENU_TEXTS))
async def tz_menu_cancel(
    message: Message, user: User, state: FSMContext, is_admin: bool,
) -> None:
    """User tapped a menu button instead of typing a timezone — cancel cleanly."""
    await state.clear()
    await message.answer(
        "Timezone entry cancelled. Use the menu to continue.",
        reply_markup=main_menu(is_admin=is_admin),
    )


@router.message(SettingsForm.typing_timezone)
async def apply_manual_timezone(
    message: Message, session: AsyncSession, user: User, state: FSMContext,
) -> None:
    tz_input = (message.text or "").strip()

    try:
        ZoneInfo(tz_input)
    except (ZoneInfoNotFoundError, ValueError):
        await message.answer(
            f"❌ <code>{tz_input or '(empty)'}</code> isn't a valid IANA timezone.\n\n"
            "Try again (e.g. <code>Africa/Lagos</code>), or tap below to go back.",
            reply_markup=_tz_back_kb(),
        )
        return

    await state.clear()
    user.timezone = tz_input
    await session.commit()
    await message.answer(
        f"✅ Timezone set to <code>{tz_input}</code>.",
        reply_markup=_tz_menu_kb(),
    )


@router.message(F.text == BTN.HELP)
async def help_message(message: Message) -> None:
    await message.answer(
        "❓ <b>HELP & GUIDE</b>\n\n"
        "Your personal economic-news and trading-session assistant, "
        "right inside Telegram.\n\n"
        f"{DIVIDER}\n\n"
        "📅 <b>Calendar</b>\n"
        "Browse today, tomorrow, or the whole week's economic releases "
        "in your timezone. Released events are marked ✅ and pending release show ⏳.\n\n"
        "🔔 <b>My Alerts</b>\n"
        "See your active alert settings and the next events that will "
        "trigger notifications.\n\n"
        "🕐 <b>Sessions</b>\n"
        "Toggle alerts for Sydney, Tokyo, London, and New York session opens.\n\n"
        "📩 <b>Destinations</b>\n"
        "Send alerts to your personal chat, a Telegram group, or a channel.\n\n"
        "📊 <b>Preferences</b>\n"
        "Impact level, currency or instrument filters, and alert timings.\n\n"
        "⚙️ <b>Settings</b>\n"
        "Change your display timezone.\n\n"
        f"{DIVIDER}\n\n"
        "⏰ <b>How alerts work</b>\n"
        "You'll be notified at 1h, 30m, 15m, 5m before a release, and at the "
        "moment of release — whichever you enable. When the actual result is "
        "published, a follow-up notification is sent (if you enabled Result Notifications).\n\n"
    )