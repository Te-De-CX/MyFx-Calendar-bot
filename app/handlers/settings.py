from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import BTN, DIVIDER
from app.db.models import User

router = Router(name="settings")

COMMON_TIMEZONES = [
    ("Africa/Lagos", "🇳🇬 Lagos"),
    ("Europe/London", "🇬🇧 London"),
    ("Europe/Berlin", "🇩🇪 Berlin"),
    ("America/New_York", "🇺🇸 New York"),
    ("America/Chicago", "🇺🇸 Chicago"),
    ("Asia/Dubai", "🇦🇪 Dubai"),
    ("Asia/Tokyo", "🇯🇵 Tokyo"),
    ("Asia/Singapore", "🇸🇬 Singapore"),
    ("Australia/Sydney", "🇦🇺 Sydney"),
    ("UTC", "🌐 UTC"),
]


def timezone_menu() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=label, callback_data=f"tz:set:{name}")]
        for name, label in COMMON_TIMEZONES
    ]
    rows.append([InlineKeyboardButton(text="✍️ Type a timezone", callback_data="tz:manual")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(F.text == BTN.SETTINGS)
async def settings_home(message: Message, user: User) -> None:
    await message.answer(
        "⚙️ <b>SETTINGS</b>\n\n"
        f"🌍 <b>Timezone</b>\n   {user.timezone}\n\n"
        "All alert and calendar times are rendered in this timezone.\n\n"
        f"{DIVIDER}\n\n"
        "Tap a timezone below to change it.",
        reply_markup=timezone_menu(),
    )


@router.callback_query(F.data.startswith("tz:set:"))
async def set_timezone(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    tz_name = call.data.split(":", 2)[2]

    if user.timezone == tz_name:
        await call.answer("Already set to this timezone")
        return

    user.timezone = tz_name
    await session.commit()
    await call.answer(f"Timezone set to {tz_name}")

    try:
        await call.message.edit_text(
            "⚙️ <b>SETTINGS</b>\n\n"
            f"🌍 <b>Timezone</b>\n   {tz_name}\n\n"
            "All alert and calendar times are rendered in this timezone.\n\n"
            f"{DIVIDER}\n\n"
            "Tap a timezone below to change it.",
            reply_markup=timezone_menu(),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        raise


@router.callback_query(F.data == "tz:manual")
async def prompt_manual_timezone(call: CallbackQuery) -> None:
    await call.answer()
    await call.message.edit_text(
        "✍️ <b>Custom timezone</b>\n\n"
        "Send your IANA timezone name, for example:\n\n"
        "<code>Africa/Lagos</code>\n"
        "<code>Europe/London</code>\n"
        "<code>America/New_York</code>"
    )


@router.message(F.text.regexp(r"^[A-Za-z]+/[A-Za-z_]+$"))
async def apply_manual_timezone(message: Message, session: AsyncSession, user: User) -> None:
    from app.utils.timezones import resolve_tz

    tz = resolve_tz(message.text.strip())
    user.timezone = str(tz)
    await session.commit()
    await message.answer(
        f"✅ Timezone set to <b>{user.timezone}</b>.",
        reply_markup=timezone_menu(),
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
        "published, a follow-up notification is sent.\n\n"
    )