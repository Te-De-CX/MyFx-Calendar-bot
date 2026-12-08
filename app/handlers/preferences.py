from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import BTN, DIVIDER
from app.db.models import User
from app.handlers.onboarding import (
    CURRENCY_SPEC, IMPACT_SPEC, INSTRUMENT_SPEC, SPECS, TIMING_SPEC, _selected,
)
from app.keyboards.inline import (
    mode_switch_confirm_kb,
    render_multiselect,
    render_multiselect_text,
)

router = Router(name="preferences")


# ------------------------------------------------------------ render helpers
def _render_mode_aware_text(spec, selected, current_mode):
    """Mode-aware text for cur/ins sub-screens.

    Falls back to render_multiselect_text for imp / tim / ses / sum.
    """
    if spec.key not in ("cur", "ins"):
        return render_multiselect_text(spec, selected)

    target_mode = "currency" if spec.key == "cur" else "instrument"
    is_active = current_mode == target_mode

    # Selected line
    if "__all__" in selected:
        chosen_line = "Selected: <b>All</b>"
    elif selected:
        items = sorted(selected)
        if len(items) <= 6:
            chosen_line = f"Selected ({len(items)}): {', '.join(items)}"
        else:
            shown = ", ".join(items[:6])
            chosen_line = f"Selected ({len(items)}): {shown}, +{len(items) - 6} more"
    else:
        chosen_line = "<i>nothing selected yet</i>"

    if is_active:
        banner = (
            "✅ <b>ACTIVE</b> — Your alerts filter by these\n\n"
            "<i>Tap to toggle. Changes apply immediately.</i>"
        )
    else:
        # other_mode = the mode the user is currently in (what alerts filter by).
        # this_mode_plural = the screen the user is viewing (what's NOT active).
        # this_mode_singular = for the "Switch to X mode" CTA sentence.
        other_mode = "instruments" if target_mode == "currency" else "currencies"
        other_mode_label = "📈 Instrument" if target_mode == "currency" else "💱 Currency"
        this_mode_plural = "instruments" if target_mode == "instrument" else "currencies"
        this_mode_singular = target_mode
        banner = (
            f"⚠️ <b>INACTIVE</b> — Not used for alerts\n\n"
            f"You're in {other_mode_label} mode. These are saved, but your "
            f"alerts currently filter by {other_mode}, not {this_mode_plural}.\n\n"
            f"Switch to {this_mode_singular} mode to activate these."
        )

    return f"<b>{spec.title}</b>\n\n{banner}\n\n{DIVIDER}\n\n{chosen_line}"


def render_cur_ins_with_mode(spec, selected, current_mode, dest_id=None):
    """Render cur/ins spec with mode-aware text + CTA button (when inactive).

    Returns (text, markup).
    dest_id=None -> user-level (pref:force_mode callback)
    dest_id=<id> -> destination-level (dpm:force_mode callback)
    """
    text = _render_mode_aware_text(spec, selected, current_mode)
    markup = render_multiselect(spec, selected)

    if spec.key in ("cur", "ins"):
        target_mode = "currency" if spec.key == "cur" else "instrument"
        if current_mode != target_mode:
            target_label = "Currency" if target_mode == "currency" else "Instrument"
            if dest_id is None:
                cb = f"pref:force_mode:{target_mode}"
            else:
                cb = f"dpm:force_mode:{dest_id}:{target_mode}"
            cta_row = [InlineKeyboardButton(
                text=f"🔄 Switch to {target_label} mode",
                callback_data=cb,
            )]
            new_kb = list(markup.inline_keyboard)
            new_kb.insert(-1, cta_row)
            markup = InlineKeyboardMarkup(inline_keyboard=new_kb)

    return text, markup


# ------------------------------------------------------------ preferences home
def _pref_menu_kb(active_mode: str) -> InlineKeyboardMarkup:
    cur_mark = " ✅" if active_mode == "currency" else ""
    ins_mark = " ✅" if active_mode == "instrument" else ""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🎯 Impact", callback_data="pref:open:imp"),
            InlineKeyboardButton(text=f"💱 Currencies{cur_mark}", callback_data="pref:open:cur"),
        ],
        [
            InlineKeyboardButton(text=f"📈 Instruments{ins_mark}", callback_data="pref:open:ins"),
            InlineKeyboardButton(text="⏰ Alert Timing", callback_data="pref:open:tim"),
        ],
        [
            InlineKeyboardButton(text="🕐 Sessions", callback_data="pref:open:ses"),
            InlineKeyboardButton(text="📬 Summaries", callback_data="pref:open:sum"),
        ],
        [
            InlineKeyboardButton(text="📢 Results", callback_data="pref:result"),
            InlineKeyboardButton(text="🔀 Switch mode", callback_data="pref:mode"),
        ],
    ])


def build_preferences_message(user: User) -> tuple[str, InlineKeyboardMarkup]:
    prefs = user.preferences

    impacts = ", ".join(
        k.title() for k, a in (
            ("high", "high_impact"),
            ("medium", "medium_impact"),
            ("low", "low_impact"),
        ) if getattr(prefs, a)
    ) or "—"

    if prefs.filter_type == "currency":
        mode_icon = "💱"
        mode_name_upper = "CURRENCIES"
    else:
        mode_icon = "📈"
        mode_name_upper = "INSTRUMENTS"

    mode_badge = (
        f"╔══════════════════════════╗\n"
        f"║  {mode_icon} ACTIVE MODE: {mode_name_upper}  ║\n"
        f"╚══════════════════════════╝"
    )

    if prefs.filter_type == "instrument":
        items = list(prefs.instruments or [])
        follow_count = f" ({len(items)})" if items else ""
        follow_str = ", ".join(items) if items else "—"
    else:
        currencies = prefs.currencies or []
        if "__all__" in currencies:
            follow_count = ""
            follow_str = "All currencies"
        else:
            items = [c for c in currencies if c != "__all__"]
            follow_count = f" ({len(items)})" if items else ""
            follow_str = ", ".join(items) if items else "—"

    timings = ", ".join(prefs.enabled_timings) or "—"
    sessions = ", ".join(prefs.enabled_sessions) or "—"
    summaries = ", ".join(
        {"daily": "Daily", "weekly": "Weekly"}[s] for s in prefs.enabled_summaries
    ) or "—"
    result_state = "Enabled" if prefs.alert_result else "Disabled"

    text = (
        "📊 <b>YOUR PREFERENCES</b>\n\n"
        f"{mode_badge}\n\n"
        f"🎯 <b>Impact</b> · {impacts}\n"
        f"{mode_icon} <b>Following</b>{follow_count} · {follow_str}\n"
        f"⏰ <b>Alert timings</b> · {timings}\n"
        f"🕐 <b>Sessions</b> · {sessions}\n"
        f"📢 <b>Result alerts</b> · {result_state}\n"
        f"📅 <b>Summaries</b> · {summaries}\n"
        f"🌍 <b>Timezone</b> · {user.timezone}\n\n"
        f"{DIVIDER}\n\n"
        "<i>Tap any option below to edit.</i>"
    )
    return text, _pref_menu_kb(prefs.filter_type)


@router.message(F.text == BTN.PREFERENCES)
async def preferences_home(message: Message, user: User) -> None:
    text, markup = build_preferences_message(user)
    await message.answer(text, reply_markup=markup)


# ------------------------------------------------------------ open category
@router.callback_query(F.data.startswith("pref:open:"))
async def open_section(call: CallbackQuery, user: User) -> None:
    field = call.data.split(":")[2]
    spec = SPECS.get(field)
    if spec is None:
        await call.answer("Unknown category", show_alert=True)
        return
    selected = _selected(user.preferences, field)

    await call.answer()
    text, markup = render_cur_ins_with_mode(
        spec, selected, user.preferences.filter_type,
    )
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


# ------------------------------------------------------------ result toggle
@router.callback_query(F.data == "pref:result")
async def toggle_result_notifications(
    call: CallbackQuery, session: AsyncSession, user: User,
) -> None:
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


# ------------------------------------------------------------ mode switch
async def _show_mode_confirm(
    call: CallbackQuery, user: User, target: str,
) -> None:
    """Render the confirmation screen for switching to `target` mode."""
    prefs = user.preferences
    current = prefs.filter_type

    if current == target:
        await call.answer("Already in that mode")
        return

    if target == "instrument":
        current_icon, current_name = "💱", "Currency"
        target_icon, target_name = "📈", "Instrument"
        current_raw = list(prefs.currencies or [])
        target_raw = list(prefs.instruments or [])
    else:
        current_icon, current_name = "📈", "Instrument"
        target_icon, target_name = "💱", "Currency"
        current_raw = list(prefs.instruments or [])
        target_raw = list(prefs.currencies or [])

    current_all = "__all__" in current_raw
    target_all = "__all__" in target_raw
    current_items = [c for c in current_raw if c != "__all__"]
    target_items = [c for c in target_raw if c != "__all__"]

    if current_all:
        current_display = "All currencies"
    elif current_items:
        current_display = ", ".join(current_items)
    else:
        current_display = None

    if target_all:
        target_display = "All currencies"
    elif target_items:
        target_display = ", ".join(target_items)
    else:
        target_display = None

    lines = ["🔀 <b>SWITCH FILTER MODE</b>", ""]
    lines.append(f"<b>Current:</b> {current_icon} {current_name}")
    if current_display:
        lines.append(f"Currently filtering by: <b>{current_display}</b>")
        if target == "instrument" and target_display:
            lines.append("<i>(unless also flagged via instruments)</i>")
    else:
        lines.append(
            f"<i>No {current_name.lower()}s selected — alerts may not be firing</i>"
        )

    lines.append("")
    lines.append(f"<b>New:</b> {target_icon} {target_name}")
    if target_display:
        lines.append(f"Will filter by: <b>{target_display}</b>")
    else:
        lines.append(
            f"<i>No {target_name.lower()}s yet — you'll pick them after switching</i>"
        )

    lines.append("")
    lines.append("⚠️ This changes how you receive ALL personal alerts.")
    lines.append("Destination custom filters stay unchanged.")

    try:
        await call.message.edit_text(
            "\n".join(lines),
            reply_markup=mode_switch_confirm_kb(target),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data == "pref:mode")
async def toggle_mode_prompt(call: CallbackQuery, user: User) -> None:
    prefs = user.preferences
    target = "instrument" if prefs.filter_type == "currency" else "currency"
    await _show_mode_confirm(call, user, target)


@router.callback_query(F.data.startswith("pref:force_mode:"))
async def force_mode_prompt(call: CallbackQuery, user: User) -> None:
    target = call.data.split(":")[2]
    if target not in ("currency", "instrument"):
        await call.answer("Invalid mode", show_alert=True)
        return
    await _show_mode_confirm(call, user, target)


@router.callback_query(F.data.startswith("pref:mode_apply:"))
async def apply_mode(
    call: CallbackQuery, session: AsyncSession, user: User,
) -> None:
    target = call.data.split(":")[2]
    if target not in ("currency", "instrument"):
        await call.answer("Invalid mode", show_alert=True)
        return

    prefs = user.preferences
    if prefs.filter_type == target:
        await call.answer("Already in that mode")
        return

    prefs.filter_type = target
    await session.commit()
    await call.answer(f"Switched to {target} mode")

    spec = INSTRUMENT_SPEC if target == "instrument" else CURRENCY_SPEC
    selected = _selected(prefs, spec.key)
    text, markup = render_cur_ins_with_mode(spec, selected, target)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data == "pref:mode_cancel")
async def cancel_mode_switch(call: CallbackQuery, user: User) -> None:
    await call.answer()
    text, markup = build_preferences_message(user)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise