from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import BTN, DIVIDER
from app.db.models import User
from app.handlers.onboarding import (
    CURRENCY_SPEC, IMPACT_SPEC, INSTRUMENT_SPEC, SPECS, TIMING_SPEC, _selected,
)
from app.keyboards.inline import (
    InlineKeyboardButton, InlineKeyboardMarkup, render_multiselect, render_multiselect_text,
)

router = Router(name="preferences")

PREF_MENU = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="📊 News Impact", callback_data="pref:open:imp")],
    [InlineKeyboardButton(text="💱 Currencies", callback_data="pref:open:cur")],
    [InlineKeyboardButton(text="📈 Instruments", callback_data="pref:open:ins")],
    [InlineKeyboardButton(text="⏰ Alert Timing", callback_data="pref:open:tim")],
    [InlineKeyboardButton(text="📬 Summaries", callback_data="pref:open:sum")],
    [InlineKeyboardButton(text="📢 Result Notifications", callback_data="pref:result")],
    [InlineKeyboardButton(text="🔀 Filter Mode", callback_data="pref:mode")],
])


def build_preferences_message(user: User) -> tuple[str, InlineKeyboardMarkup]:
    prefs = user.preferences

    impacts = ", ".join(
        k.title() for k, a in (
            ("high", "high_impact"), ("medium", "medium_impact"), ("low", "low_impact")
        ) if getattr(prefs, a)
    ) or "—"

    if prefs.filter_type == "instrument":
        filters = ", ".join(prefs.instruments or []) or "—"
        mode = "📈 Instruments"
    else:
        filters = ", ".join(
            c for c in (prefs.currencies or []) if c != "__all__"
        ) or ("All currencies" if "__all__" in (prefs.currencies or []) else "—")
        mode = "💱 Currency"

    timings = ", ".join(prefs.enabled_timings) or "—"
    sessions = ", ".join(prefs.enabled_sessions) or "—"
    summaries = ", ".join(
        {"daily": "Daily", "weekly": "Weekly"}[s] for s in prefs.enabled_summaries
    ) or "—"
    result_state = "Enabled" if prefs.alert_result else "Disabled"

    text = (
        "📊 <b>MY PREFERENCES</b>\n\n"
        "Here's how your alerts are configured.\n\n"
        f"{DIVIDER}\n\n"
        f"🎯 <b>Impact</b>  ·  {impacts}\n\n"
        f"🌐 <b>Filter mode</b>  ·  {mode}\n\n"
        f"📌 <b>Following</b>\n   {filters}\n\n"
        f"⏰ <b>Alert timings</b>\n   {timings}\n\n"
        f"🕐 <b>Sessions</b>\n   {sessions}\n\n"
        f"📬 <b>Summaries</b>\n   {summaries}\n\n"
        f"📢 <b>Result notifications</b>  ·  {result_state}\n\n"
        f"🌍 <b>Timezone</b>  ·  {user.timezone}\n\n"
        f"{DIVIDER}\n\n"
        "<i>Tap any option below to edit.</i>"
    )
    return text, PREF_MENU


@router.message(F.text == BTN.PREFERENCES)
async def preferences_home(message: Message, user: User) -> None:
    text, markup = build_preferences_message(user)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("pref:open:"))
async def open_section(call: CallbackQuery, user: User) -> None:
    field = call.data.split(":")[2]
    spec = SPECS[field]
    selected = _selected(user.preferences, field)
    await call.answer()
    try:
        await call.message.edit_text(
            render_multiselect_text(spec, selected),
            reply_markup=render_multiselect(spec, selected),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data == "pref:result")
async def toggle_result_notifications(
    call: CallbackQuery, session: AsyncSession, user: User
) -> None:
    """Toggle result notifications (the follow-up actual-value message)."""
    prefs = user.preferences
    prefs.alert_result = not prefs.alert_result
    await session.commit()

    state = "enabled" if prefs.alert_result else "disabled"
    await call.answer(f"Result notifications {state}")

    text, markup = build_preferences_message(user)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data == "pref:mode")
async def toggle_mode(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    prefs = user.preferences
    target = "instrument" if prefs.filter_type == "currency" else "currency"

    if target == "instrument" and not prefs.instruments:
        await call.answer(
            "Pick at least one instrument in 📈 Instruments first, then switch.",
            show_alert=True,
        )
        return
    if target == "currency" and not prefs.currencies:
        await call.answer(
            "Pick at least one currency in 💱 Currencies first, then switch.",
            show_alert=True,
        )
        return

    prefs.filter_type = target
    await session.commit()
    spec = INSTRUMENT_SPEC if target == "instrument" else CURRENCY_SPEC
    selected = _selected(prefs, spec.key)
    await call.answer(f"Switched to {target} mode")
    try:
        await call.message.edit_text(
            render_multiselect_text(spec, selected),
            reply_markup=render_multiselect(spec, selected),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise