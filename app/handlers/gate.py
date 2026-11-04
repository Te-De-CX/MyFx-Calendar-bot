"""Channel gate — shown at the end of onboarding.

Flow:
  onboarding finishes → sets step='gate' → show_gate_screen()
  user taps Join → Telegram folder opens (joins both in one tap)
  user taps Verify → get_chat_member(primary_channel_handle), retried 3x
    joined       → set onboarded_at → dashboard
    not joined   → toast + follow-up message, stay on gate
    network err  → retry 3x, then fail-open + warn user (protect against lockout)

Only the PRIMARY channel is verified. The SECONDARY channel is bundled
via the folder link but never checked.
"""

import asyncio
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramNetworkError,
)
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import (
    DIVIDER,
    TRADING_SESSIONS_BY_KEY,
    VERIFY_BUTTON_LABEL,
)
from app.db.models import User
from app.keyboards.reply import main_menu
from app.utils.timezones import utcnow

log = logging.getLogger(__name__)
router = Router(name="gate")
settings = get_settings()


def gate_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"📢 {settings.join_button_label}",
            url=settings.channel_folder_url,
        )],
        [InlineKeyboardButton(
            text=VERIFY_BUTTON_LABEL,
            callback_data="gate:verify",
        )],
    ])


def format_preferences_summary(user: User) -> str:
    prefs = user.preferences

    impact_labels = [
        {"high": "High", "medium": "Medium", "low": "Low"}[key]
        for key, attr in (
            ("high", "high_impact"),
            ("medium", "medium_impact"),
            ("low", "low_impact"),
        )
        if getattr(prefs, attr)
    ]
    impacts_str = ", ".join(impact_labels) or "—"

    if prefs.filter_type == "instrument":
        following = ", ".join(prefs.instruments or []) or "—"
    else:
        if "__all__" in (prefs.currencies or []):
            following = "All currencies"
        else:
            following = ", ".join(prefs.currencies or []) or "—"

    timings_str = ", ".join(prefs.enabled_timings) or "—"

    session_labels = [
        TRADING_SESSIONS_BY_KEY[k].label
        for k in prefs.enabled_sessions
        if k in TRADING_SESSIONS_BY_KEY
    ]
    sessions_str = ", ".join(session_labels) or "—"

    return (
        f"📊 <b>Impact</b>     ·  {impacts_str}\n"
        f"💱 <b>Following</b>  ·  {following}\n"
        f"⏰ <b>Alerts</b>     ·  {timings_str}\n"
        f"🌍 <b>Sessions</b>   ·  {sessions_str}"
    )


async def show_gate_screen(message: Message, user: User) -> None:
    summary = format_preferences_summary(user)
    text = (
        "🎉 <b>Setup complete!</b>\n\n"
        "Here's what we've configured for you:\n\n"
        f"{summary}\n\n"
        f"{DIVIDER}\n\n"
        "🔒 <b>Unlock your dashboard</b>\n\n"
        "Join both channels in one tap:\n\n"
        f"📊 <b>{settings.primary_channel_name}</b>\n"
        f"   {settings.primary_channel_description}\n\n"
        f"🛠 <b>{settings.secondary_channel_name}</b>\n"
        f"   {settings.secondary_channel_description}\n\n"
        f"Tap verify once you've joined {settings.primary_channel_name}."
    )
    await message.answer(text, reply_markup=gate_keyboard())


@router.callback_query(F.data == "gate:verify")
async def verify(call: CallbackQuery, session: AsyncSession, user: User, bot: Bot) -> None:
    # Answer IMMEDIATELY — clears the spinner, guarantees we're within TTL.
    # If it fails (query too old), ignore — it's cosmetic, not state-changing.
    try:
        await call.answer()
    except TelegramBadRequest:
        pass

    # Already onboarded: show the dashboard so a stray re-tap can't strand
    # the user on the gate screen without a keyboard.
    if user.is_onboarded:
        is_admin = user.telegram_id in settings.admin_id_set
        await call.message.answer(
            "🏠 <b>Dashboard</b>\n\n"
            "You're already verified. Everything's one tap away.",
            reply_markup=main_menu(is_admin=is_admin),
        )
        return

    # Retry get_chat_member up to 3 times on transient network errors.
    # BadRequest (CHAT_ADMIN_REQUIRED, chat not found) is NOT retried — that's
    # an infrastructure failure, not a transient blip, and we can't fix it by
    # waiting.
    joined: bool | None = None
    last_error: Exception | None = None

    for attempt in range(3):
        try:
            member = await bot.get_chat_member(
                settings.primary_channel_handle, user.telegram_id
            )
            joined = member.status in {"member", "administrator", "creator"}
            last_error = None
            break
        except TelegramBadRequest as exc:
            # Bot is not admin / channel not found → can't verify, must fail-open
            last_error = exc
            joined = None
            break
        except TelegramNetworkError as exc:
            last_error = exc
            if attempt < 2:
                await asyncio.sleep(1.0 * (attempt + 1))
                continue
            joined = None  # all retries exhausted
            break
        except Exception as exc:
            last_error = exc
            joined = None
            break

    # --- Confirmed NOT joined ---
    if joined is False:
        await call.message.answer(
            f"⚠️ You haven't joined <b>{settings.primary_channel_name}</b> yet.\n\n"
            "Tap 📢 Join Channels to Unlock below, then tap Verify again.",
            reply_markup=gate_keyboard(),
        )
        return

    # --- Joined, OR fail-open (joined is True or None) ---
    user.onboarded_at = utcnow()
    user.onboarding_step = "done"
    await session.commit()

    if joined is None:
        log.warning(
            "gate verify FAILED OPEN for user %s after retries: %s",
            user.telegram_id, last_error,
        )
        notice = (
            "⚠️ <b>We couldn't confirm your membership</b> (network issue), "
            "so we've unlocked your dashboard for now.\n\n"
            f"For full access, please make sure you've joined "
            f"<b>{settings.primary_channel_name}</b> "
            f"({settings.primary_channel_handle})."
        )
    else:
        notice = "✅ <b>Channel verified — you're in!</b>"

    # Edit the gate message to reflect the outcome
    try:
        await call.message.edit_text(notice, disable_web_page_preview=True)
    except TelegramBadRequest:
        # If edit fails (message deleted, etc.), send a new message instead
        await call.message.answer(notice, disable_web_page_preview=True)

    # Send the dashboard keyboard — this is what actually unlocks the bot
    is_admin = user.telegram_id in settings.admin_id_set
    await call.message.answer(
        "🏠 <b>Dashboard</b>\n\n"
        "Everything's one tap away. Pick an option below.",
        reply_markup=main_menu(is_admin=is_admin),
    )