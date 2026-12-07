"""Per-destination filter editor. See module docstring in original for context."""

import logging
from dataclasses import replace

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Destination, User, UserPreference
from app.handlers.onboarding import (
    CURRENCY_SPEC,
    IMPACT_SPEC,
    INSTRUMENT_SPEC,
    SESSION_SPEC,
    TIMING_SPEC,
)
from app.keyboards.inline import MultiSelectSpec, render_multiselect, render_multiselect_text

log = logging.getLogger(__name__)
router = Router(name="destination_preferences")

FIELD_MAP = {
    "imp": "impacts",
    "cur": "currencies",
    "ins": "instruments",
    "tim": "timings",
    "ses": "sessions",
}

SPECS_BY_KEY = {
    "imp": IMPACT_SPEC,
    "cur": CURRENCY_SPEC,
    "ins": INSTRUMENT_SPEC,
    "tim": TIMING_SPEC,
    "ses": SESSION_SPEC,
}

DEST_SPEC_PREFIX = "dpms"


def _spec_for_dest(
    base_spec: MultiSelectSpec, dest_id: int, spec_key: str,
) -> MultiSelectSpec:
    return replace(
        base_spec,
        key=spec_key,
        cb_prefix=DEST_SPEC_PREFIX,
        cb_extra=f"{dest_id}:",
    )


def _selected_for_dest(dest: Destination, spec_key: str) -> set[str]:
    field = FIELD_MAP[spec_key]
    return set((dest.settings or {}).get(field) or [])


async def _owned_dest(session: AsyncSession, user: User, dest_id: int) -> Destination | None:
    dest = await session.get(Destination, dest_id)
    if dest is None or dest.owner_id != user.id:
        return None
    return dest


async def _load_prefs(session: AsyncSession, user: User) -> UserPreference | None:
    return (
        await session.execute(
            select(UserPreference).where(UserPreference.user_id == user.id)
        )
    ).scalar_one_or_none()


def _dest_result_enabled(dest: Destination, prefs: UserPreference) -> bool:
    """Result setting for a destination — custom override or prefs fallback."""
    settings = dest.settings or {}
    val = settings.get("result")
    if val is None:
        return bool(prefs.alert_result)
    return bool(val)


def _dest_current_mode(dest: Destination, prefs: UserPreference) -> str:
    return (dest.settings or {}).get("filter_type", prefs.filter_type)


def render_custom_menu(
    dest: Destination, prefs: UserPreference,
) -> tuple[str, InlineKeyboardMarkup]:
    settings = dest.settings or {}
    filter_type = _dest_current_mode(dest, prefs)

    if filter_type == "currency":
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

    impacts = ", ".join(
        k.title() for k in ("high", "medium", "low")
        if k in (settings.get("impacts") or [])
    ) or "—"

    if filter_type == "instrument":
        following_items = settings.get("instruments") or []
        following = ", ".join(following_items) if following_items else "—"
    else:
        currencies = settings.get("currencies") or []
        if "__all__" in currencies:
            following = "All currencies"
        else:
            following_items = [c for c in currencies if c != "__all__"]
            following = ", ".join(following_items) if following_items else "—"

    timings = ", ".join(settings.get("timings") or []) or "—"
    sessions = ", ".join(settings.get("sessions") or []) or "—"
    result_state = "Enabled" if _dest_result_enabled(dest, prefs) else "Disabled"

    title = dest.chat_title or dest.destination_type.title()

    text = (
        f"⚙️ <b>Custom filters for {title}</b>\n\n"
        f"{mode_badge}\n\n"
        f"🎯 <b>Impact</b> · {impacts}\n"
        f"{mode_icon} <b>Following</b> · {following}\n"
        f"⏰ <b>Timings</b> · {timings}\n"
        f"🕐 <b>Sessions</b> · {sessions}\n"
        f"📢 <b>Results</b> · {result_state}\n\n"
        f"<i>These filters apply only to this destination.</i>"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🎯 Impact", callback_data=f"dpm:open:imp:{dest.id}"),
            InlineKeyboardButton(text="💱 Currencies", callback_data=f"dpm:open:cur:{dest.id}"),
        ],
        [
            InlineKeyboardButton(text="📈 Instruments", callback_data=f"dpm:open:ins:{dest.id}"),
            InlineKeyboardButton(text="⏰ Timings", callback_data=f"dpm:open:tim:{dest.id}"),
        ],
        [
            InlineKeyboardButton(text="🕐 Sessions", callback_data=f"dpm:open:ses:{dest.id}"),
            InlineKeyboardButton(text="📢 Results", callback_data=f"dpm:result:{dest.id}"),
        ],
        [
            InlineKeyboardButton(text="🔀 Mode", callback_data=f"dpm:mode:{dest.id}"),
        ],
        [
            InlineKeyboardButton(
                text="⬅️ Back to destination", callback_data=f"dst:view:{dest.id}",
            ),
        ],
    ])
    return text, kb


@router.callback_query(F.data.startswith("dpm:menu:"))
async def open_menu(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned_dest(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    prefs = await _load_prefs(session, user)
    if prefs is None:
        await call.answer("Preferences not found", show_alert=True)
        return

    text, markup = render_custom_menu(dest, prefs)
    await call.answer()
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data.startswith("dpm:open:"))
async def open_category(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    parts = call.data.split(":")
    if len(parts) != 4:
        await call.answer("Malformed callback", show_alert=True)
        return
    _, _, spec_key, dest_id_str = parts
    dest_id = int(dest_id_str)

    dest = await _owned_dest(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return

    base_spec = SPECS_BY_KEY.get(spec_key)
    if base_spec is None:
        await call.answer("Unknown category", show_alert=True)
        return

    prefs = await _load_prefs(session, user)
    if prefs is None:
        await call.answer("Preferences not found", show_alert=True)
        return

    spec = _spec_for_dest(base_spec, dest_id, spec_key)
    selected = _selected_for_dest(dest, spec_key)
    current_mode = _dest_current_mode(dest, prefs)

    from app.handlers.preferences import render_cur_ins_with_mode
    text, markup = render_cur_ins_with_mode(spec, selected, current_mode, dest_id)

    await call.answer()
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data.startswith("dpm:force_mode:"))
async def dpm_force_mode(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    parts = call.data.split(":")
    if len(parts) != 4:
        await call.answer("Malformed callback", show_alert=True)
        return
    _, _, dest_id_str, target = parts
    dest_id = int(dest_id_str)

    if target not in ("currency", "instrument"):
        await call.answer("Invalid mode", show_alert=True)
        return

    dest = await _owned_dest(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return

    prefs = await _load_prefs(session, user)
    if prefs is None:
        await call.answer("Preferences not found", show_alert=True)
        return

    settings = dict(dest.settings or {})
    settings["filter_type"] = target
    dest.settings = settings
    await session.commit()
    await call.answer(f"Switched to {target} mode")

    spec_key = "cur" if target == "currency" else "ins"
    base_spec = SPECS_BY_KEY[spec_key]
    spec = _spec_for_dest(base_spec, dest_id, spec_key)
    selected = _selected_for_dest(dest, spec_key)

    from app.handlers.preferences import render_cur_ins_with_mode
    text, markup = render_cur_ins_with_mode(spec, selected, target, dest_id)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data.startswith(f"{DEST_SPEC_PREFIX}:"))
async def handle_toggle(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    parts = call.data.split(":")
    if len(parts) < 4:
        await call.answer("Malformed callback", show_alert=True)
        return
    _, spec_key, dest_id_str, *value_parts = parts
    dest_id = int(dest_id_str)
    value = ":".join(value_parts)

    dest = await _owned_dest(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return

    base_spec = SPECS_BY_KEY.get(spec_key)
    if base_spec is None:
        await call.answer("Unknown category", show_alert=True)
        return

    prefs = await _load_prefs(session, user)
    if prefs is None:
        await call.answer("Preferences not found", show_alert=True)
        return

    spec = _spec_for_dest(base_spec, dest_id, spec_key)
    current_mode = _dest_current_mode(dest, prefs)

    if value == "__done__":
        await call.answer()
        text, markup = render_custom_menu(dest, prefs)
        try:
            await call.message.edit_text(text, reply_markup=markup)
        except TelegramBadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                raise
        return

    field = FIELD_MAP[spec_key]
    settings = dict(dest.settings or {})
    current = set(settings.get(field) or [])

    if value == "__all__":
        current = set() if current else {"__all__"}
    elif "__all__" in current:
        current.discard("__all__")
        current.add(value)
    elif value in current:
        current.discard(value)
    else:
        current.add(value)

    settings[field] = sorted(current)
    dest.settings = settings
    await session.commit()

    await call.answer()

    from app.handlers.preferences import render_cur_ins_with_mode
    text, markup = render_cur_ins_with_mode(spec, current, current_mode, dest_id)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            return
        raise


@router.callback_query(F.data.startswith("dpm:result:"))
async def toggle_result(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned_dest(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    prefs = await _load_prefs(session, user)
    if prefs is None:
        await call.answer("Preferences not found", show_alert=True)
        return

    current = _dest_result_enabled(dest, prefs)
    new_val = not current

    settings = dict(dest.settings or {})
    settings["result"] = new_val
    dest.settings = settings
    await session.commit()

    await call.answer(f"Result notifications {'enabled' if new_val else 'disabled'}")
    text, markup = render_custom_menu(dest, prefs)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data.startswith("dpm:mode:"))
async def toggle_mode(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    """Direct toggle (no confirmation — Q4=C applies to destination level)."""
    dest_id = int(call.data.split(":")[2])
    dest = await _owned_dest(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    prefs = await _load_prefs(session, user)
    if prefs is None:
        await call.answer("Preferences not found", show_alert=True)
        return

    settings = dict(dest.settings or {})
    current_type = _dest_current_mode(dest, prefs)
    target = "instrument" if current_type == "currency" else "currency"

    if target == "instrument" and not (settings.get("instruments") or []):
        await call.answer(
            "Pick at least one instrument in 📈 Instruments first, then switch.",
            show_alert=True,
        )
        return
    if target == "currency" and not (settings.get("currencies") or []):
        await call.answer(
            "Pick at least one currency in 💱 Currencies first, then switch.",
            show_alert=True,
        )
        return

    settings["filter_type"] = target
    dest.settings = settings
    await session.commit()

    await call.answer(f"Switched to {target} mode")
    text, markup = render_custom_menu(dest, prefs)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise