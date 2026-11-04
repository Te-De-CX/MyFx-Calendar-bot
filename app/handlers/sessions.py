from aiogram import F, Router
from aiogram.types import Message

from app.constants import (
    BTN, DIVIDER, SESSION_DESCRIPTIONS, TRADING_SESSIONS,
)
from app.db.models import User
from app.handlers.onboarding import SESSION_SPEC, _selected
from app.keyboards.inline import render_multiselect

router = Router(name="sessions")


@router.message(F.text == BTN.SESSIONS)
async def session_overview(message: Message, user: User) -> None:
    prefs = user.preferences

    lines = [
        "🕐 <b>TRADING SESSIONS</b>",
        "",
        "Sessions open at fixed UTC reference times. "
        "Toggle the ones you want to be notified about.",
        "",
        DIVIDER,
    ]

    for session in TRADING_SESSIONS:
        on = getattr(prefs, session.column)
        marker = "🟢" if on else "⚪️"
        description = SESSION_DESCRIPTIONS.get(session.key, "")
        lines.append("")
        lines.append(f"{marker} {session.emoji} <b>{session.label}</b>")
        lines.append(
            f"   <code>{session.open_utc_hour:02d}:{session.open_utc_minute:02d} UTC</code>"
            + (f" · <i>{description}</i>" if description else "")
        )

    lines += [
        "",
        DIVIDER,
        "",
        "ℹ️ <i>Each enabled session sends a 30-minute warning and an open alert.</i>",
    ]

    selected = _selected(prefs, "ses")
    await message.answer(
        "\n".join(lines),
        reply_markup=render_multiselect(SESSION_SPEC, selected),
    )