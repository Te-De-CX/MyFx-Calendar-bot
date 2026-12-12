import logging
from datetime import timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    CallbackQuery, ChatMemberUpdated, InlineKeyboardButton, InlineKeyboardMarkup, Message,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import BTN, DIVIDER
from app.db.models import Destination, User, UserPreference
from app.keyboards.inline import (
    add_destination_deeplink_menu, back, destinations_menu,
)
from app.utils.timezones import utcnow

log = logging.getLogger(__name__)
router = Router(name="destinations")
settings = get_settings()

CHAT_TYPE_MAP = {
    "group": "group",
    "supergroup": "group",
    "channel": "channel",
}


# ---------------------------------------------------------------- helpers
async def _owned(session: AsyncSession, user: User, dest_id: int) -> Destination | None:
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


def _title(dest: Destination) -> str:
    icon = {"personal": "👤", "group": "👥", "channel": "📢"}.get(dest.destination_type, "📩")
    return f"{icon} {dest.chat_title or dest.destination_type}"


def _format_personal_summary_full(prefs: UserPreference, user: User) -> str:
    """Full 7-line personal filter summary (mirrors 📊 Preferences home)."""
    impacts = ", ".join(
        k.title() for k, a in (
            ("high", "high_impact"), ("medium", "medium_impact"), ("low", "low_impact"),
        ) if getattr(prefs, a)
    ) or "—"

    if prefs.filter_type == "instrument":
        mode_icon = "📈"
        items = list(prefs.instruments or [])
        follow_count = f" ({len(items)})" if items else ""
        follow_str = ", ".join(items) if items else "—"
    else:
        mode_icon = "💱"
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

    return (
        f"🎯 <b>Impact</b> · {impacts}\n"
        f"{mode_icon} <b>Following</b>{follow_count} · {follow_str}\n"
        f"⏰ <b>Alert timings</b> · {timings}\n"
        f"🕐 <b>Sessions</b> · {sessions}\n"
        f"📢 <b>Result alerts</b> · {result_state}\n"
        f"📅 <b>Summaries</b> · {summaries}\n"
        f"🌍 <b>Timezone</b> · {user.timezone}"
    )


def _tier_summary_line(dest: Destination) -> str | None:
    tier = dest.subscription_tier
    if tier is None:
        return None
    if tier == "trial" and dest.trial_expires_at:
        try:
            days_left = max(0, (dest.trial_expires_at - utcnow()).days)
        except Exception:
            days_left = 0
        return f"🎁 Free trial — {days_left} day(s) left"
    if tier == "trial_grace":
        grace_h = 0
        if dest.trial_expires_at:
            try:
                grace_end = dest.trial_expires_at + timedelta(
                    hours=settings.trial_grace_hours
                )
                grace_h = max(0, int((grace_end - utcnow()).total_seconds() // 3600))
            except Exception:
                grace_h = 0
        return f"⏰ Trial ended — {grace_h}h grace remaining"
    if tier == "paid" and dest.paid_until:
        try:
            days_left = max(0, (dest.paid_until - utcnow()).days)
        except Exception:
            days_left = 0
        return f"💳 Paid — {days_left} day(s) left"
    if tier == "free_ad":
        return "📢 Free + ad"
    if tier == "expired":
        return "⏰ Expired"
    return None


async def _user_has_used_trial(session: AsyncSession, owner_id: int) -> bool:
    """True if this user has ever had a destination with trial_used_at set.

    Guards against the multi-destination abuse path (add group A → trial,
    add group B → trial). Not bulletproof against full hard-delete + re-add
    (the Destination row is destroyed) — a User-level trial_used_at column
    would be the clean fix, flagged for Phase 3.
    """
    result = await session.execute(
        select(Destination.id)
        .where(
            Destination.owner_id == owner_id,
            Destination.trial_used_at.is_not(None),
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def _create_or_reactivate(
    session: AsyncSession,
    owner: User,
    chat_id: int,
    chat_type: str,
    chat_title: str | None,
) -> tuple[Destination, bool]:
    """Create or reactivate a destination. Returns (dest, is_new)."""
    existing = (
        await session.execute(
            select(Destination).where(Destination.telegram_chat_id == chat_id)
        )
    ).scalar_one_or_none()

    now = utcnow()
    is_new = existing is None

    if is_new:
        already_used = await _user_has_used_trial(session, owner.id)
        if settings.trial_enabled and not already_used:
            tier = "trial"
            trial_expires_at = now + timedelta(days=settings.trial_days)
            trial_used_at = now
        else:
            tier = "free_ad"
            trial_expires_at = None
            # Do not overwrite an existing marker — leave NULL if this user
            # previously consumed a trial (the marker lives on their old dest).
            trial_used_at = None if already_used else now

        dest = Destination(
            owner_id=owner.id,
            telegram_chat_id=chat_id,
            chat_type=chat_type,
            destination_type=CHAT_TYPE_MAP.get(chat_type, "group"),
            chat_title=chat_title,
            settings={"inherit": True, "activated_at": now.isoformat()},
            subscription_tier=tier,
            trial_used_at=trial_used_at,
            trial_expires_at=trial_expires_at,
        )
        session.add(dest)
    else:
        dest = existing
        dest.owner_id = owner.id
        dest.is_active = True
        dest.chat_title = chat_title
        s = dict(dest.settings or {})
        s["activated_at"] = now.isoformat()
        dest.settings = s

    await session.commit()
    await session.refresh(dest)
    return dest, is_new


def _t2b_prompt_kb(dest_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="📋 Use these filters",
            callback_data=f"dst:switch_inherit:{dest_id}",
        )],
        [InlineKeyboardButton(
            text="⚙️ Custom for this destination",
            callback_data=f"dst:switch_custom:{dest_id}",
        )],
    ])


def _render_detail(
    dest: Destination, prefs: UserPreference
) -> tuple[str, InlineKeyboardMarkup]:
    settings_dict = dest.settings or {}
    is_personal = dest.destination_type == "personal"
    is_inherit = is_personal or settings_dict.get("inherit", True)

    if is_inherit:
        impacts = ", ".join(
            k.title() for k, a in (
                ("high", "high_impact"), ("medium", "medium_impact"), ("low", "low_impact"),
            ) if getattr(prefs, a)
        ) or "—"
        if prefs.filter_type == "instrument":
            following = ", ".join(prefs.instruments or []) or "—"
        else:
            if "__all__" in (prefs.currencies or []):
                following = "All currencies"
            else:
                following = ", ".join(prefs.currencies or []) or "—"
        timings = ", ".join(prefs.enabled_timings) or "—"
        sessions = ", ".join(prefs.enabled_sessions) or "—"
        result_state = "Enabled" if prefs.alert_result else "Disabled"
        filter_label = "Inheriting from your personal preferences"
        filter_note = "<i>Updates automatically when you change preferences.</i>"
    else:
        impacts = ", ".join(
            k.title() for k in ("high", "medium", "low")
            if k in (settings_dict.get("impacts") or [])
        ) or "—"
        filter_type = settings_dict.get("filter_type", prefs.filter_type)
        if filter_type == "instrument":
            following = ", ".join(settings_dict.get("instruments") or []) or "—"
        else:
            currencies = settings_dict.get("currencies") or []
            if "__all__" in currencies:
                following = "All currencies"
            else:
                following = ", ".join(currencies) or "—"
        timings = ", ".join(settings_dict.get("timings") or []) or "—"
        sessions = ", ".join(settings_dict.get("sessions") or []) or "—"
        result_val = settings_dict.get("result")
        effective_result = bool(result_val) if result_val is not None else bool(prefs.alert_result)
        result_state = "Enabled" if effective_result else "Disabled"
        filter_label = "Custom filters"
        filter_note = "<i>These apply only to this destination.</i>"

    header_icon = {"personal": "👤", "group": "👥", "channel": "📢"}.get(
        dest.destination_type, "📩"
    )

    lines = [f"{header_icon} <b>{dest.chat_title or dest.destination_type.title()}</b>", ""]
    if not is_personal:
        lines.append(f"Type: {dest.destination_type.title()}")
        lines.append(f"Chat ID: <code>{dest.telegram_chat_id}</code>")
    lines.append(f"Status: {'🟢 active' if dest.is_active else '⚪️ paused'}")

    tier_line = _tier_summary_line(dest)
    if tier_line:
        lines.append(f"💳 <b>Subscription</b> · {tier_line}")

    lines += [
        "",
        f"<b>Filters:</b> {filter_label}",
        filter_note,
        "",
        f"🎯 <b>Impact</b> · {impacts}",
        f"💱 <b>Following</b> · {following}",
        f"⏰ <b>Timings</b> · {timings}",
        f"🕐 <b>Sessions</b> · {sessions}",
        f"📢 <b>Results</b> · {result_state}",
    ]

    text = "\n".join(lines)

    buttons = []
    if not is_personal:
        if dest.subscription_tier is not None:
            buttons.append([InlineKeyboardButton(
                text="💳 Subscription",
                callback_data=f"sub:view:{dest.id}",
            )])

        if is_inherit:
            buttons.append([InlineKeyboardButton(
                text="⚙️ Switch to custom filters",
                callback_data=f"dst:switch_custom:{dest.id}",
            )])
        else:
            buttons.append([InlineKeyboardButton(
                text="⚙️ Change custom filters",
                callback_data=f"dpm:menu:{dest.id}",
            )])
            buttons.append([InlineKeyboardButton(
                text="🎯 Switch to inherit personal",
                callback_data=f"dst:switch_inherit:{dest.id}",
            )])
        buttons.append([
            InlineKeyboardButton(
                text="🔕 Disable" if dest.is_active else "🔔 Enable",
                callback_data=f"dst:toggle:{dest.id}",
            ),
            InlineKeyboardButton(
                text="🗑 Remove",
                callback_data=f"dst:remove:{dest.id}",
            ),
        ])
    buttons.append([InlineKeyboardButton(text="⬅️ Back", callback_data="dst:list")])

    return text, InlineKeyboardMarkup(inline_keyboard=buttons)


# ---------------------------------------------------------------- list
@router.message(F.text == BTN.DESTINATIONS)
async def list_destinations(message: Message, session: AsyncSession, user: User) -> None:
    rows = [(d.id, _title(d), d.is_active) for d in user.destinations]
    await message.answer(
        "📩 <b>DESTINATIONS</b>\n\n"
        "Where should alerts be delivered?\n\n"
        "🟢 active  ⚪️ paused",
        reply_markup=destinations_menu(rows),
    )


@router.callback_query(F.data == "dst:list")
async def back_to_list(call: CallbackQuery, user: User) -> None:
    rows = [(d.id, _title(d), d.is_active) for d in user.destinations]
    await call.answer()
    try:
        await call.message.edit_text(
            "📩 <b>DESTINATIONS</b>\n\n🟢 active  ⚪️ paused",
            reply_markup=destinations_menu(rows),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


# ---------------------------------------------------------------- add flow
@router.callback_query(F.data == "dst:add")
async def add_destination(call: CallbackQuery, bot: Bot) -> None:
    await call.answer()
    me = await bot.get_me()
    try:
        await call.message.edit_text(
            "➕ <b>ADD DESTINATION</b>\n\n"
            "Choose where to send alerts:\n\n"
            "📢 <b>Channel</b> — after selecting, approve <b>both</b>:\n"
            "  • Adding <b>MyFx Calendar</b> to the channel\n"
            "  • Granting <b>Post Messages</b> permission\n\n"
            "👥 <b>Group</b> — after selecting, approve adding "
            "<b>MyFx Calendar</b>.\n\n"
            "<i>Note: you must be an admin of the group to add me.</i>",
            reply_markup=add_destination_deeplink_menu(me.username),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


# ---------------------------------------------------------------- detail
@router.callback_query(F.data.startswith("dst:view:"))
async def view_destination(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    prefs = await _load_prefs(session, user)
    if prefs is None:
        await call.answer("Preferences not found", show_alert=True)
        return

    text, markup = _render_detail(dest, prefs)
    await call.answer()
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


# ---------------------------------------------------------------- toggle
@router.callback_query(F.data.startswith("dst:toggle:"))
async def toggle_destination(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    dest.is_active = not dest.is_active
    await session.commit()
    await call.answer("Enabled" if dest.is_active else "Paused")

    prefs = await _load_prefs(session, user)
    if prefs is None:
        return
    text, markup = _render_detail(dest, prefs)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


# ---------------------------------------------------------------- remove
@router.callback_query(F.data.startswith("dst:remove:"))
async def remove_destination(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    if dest.destination_type == "personal":
        await call.answer("Your personal chat can't be removed.", show_alert=True)
        return
    await session.delete(dest)
    await session.commit()
    await call.answer("Removed")
    await back_to_list(call, user)


# ---------------------------------------------------------------- mode switches
@router.callback_query(F.data.startswith("dst:switch_inherit:"))
async def switch_to_inherit(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    if dest.destination_type == "personal":
        await call.answer("Personal chat always inherits your preferences.", show_alert=True)
        return

    s = dict(dest.settings or {})
    s["inherit"] = True
    dest.settings = s
    await session.commit()

    await call.answer("Switched to inherit personal preferences")

    prefs = await _load_prefs(session, user)
    if prefs is None:
        return
    text, markup = _render_detail(dest, prefs)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data.startswith("dst:switch_custom:"))
async def switch_to_custom(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return
    if dest.destination_type == "personal":
        await call.answer(
            "Personal chat always inherits your preferences. "
            "Use 📊 Preferences to change them.",
            show_alert=True,
        )
        return

    prefs = await _load_prefs(session, user)
    if prefs is None:
        await call.answer("Preferences not found", show_alert=True)
        return

    s = dict(dest.settings or {})
    if not s.get("impacts"):
        s["impacts"] = [
            k for k, a in (
                ("high", "high_impact"), ("medium", "medium_impact"), ("low", "low_impact"),
            ) if getattr(prefs, a)
        ]
    if not s.get("currencies"):
        s["currencies"] = list(prefs.currencies or [])
    if not s.get("instruments"):
        s["instruments"] = list(prefs.instruments or [])
    if not s.get("timings"):
        s["timings"] = list(prefs.enabled_timings)
    if not s.get("sessions"):
        s["sessions"] = list(prefs.enabled_sessions)
    if not s.get("filter_type"):
        s["filter_type"] = prefs.filter_type
    if "result" not in s:
        s["result"] = bool(prefs.alert_result)
    s["inherit"] = False
    dest.settings = s
    await session.commit()

    await call.answer("Custom filters enabled")

    from app.handlers.destination_preferences import render_custom_menu
    text, markup = render_custom_menu(dest, prefs)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


# ---------------------------------------------------------------- auto-detection
@router.my_chat_member()
async def on_bot_added(event: ChatMemberUpdated, session: AsyncSession, bot: Bot) -> None:
    new_status = event.new_chat_member.status
    chat = event.chat

    if new_status in {"left", "kicked"}:
        dest = (
            await session.execute(
                select(Destination).where(Destination.telegram_chat_id == chat.id)
            )
        ).scalar_one_or_none()
        if dest:
            dest.is_active = False
            await session.commit()
        return

    if new_status not in {"member", "administrator", "creator"}:
        return
    if chat.type not in CHAT_TYPE_MAP:
        return

    adder_id = event.from_user.id if event.from_user else None
    if adder_id is None:
        return

    # Admin check (groups only, fail-open)
    if chat.type in {"group", "supergroup"}:
        adder_is_admin = True
        try:
            adder_member = await bot.get_chat_member(chat.id, adder_id)
            adder_is_admin = adder_member.status in {"administrator", "creator"}
        except TelegramBadRequest as exc:
            log.warning("could not verify adder admin for chat %s: %s — FAILING OPEN", chat.id, exc)

        if not adder_is_admin:
            log.info("non-admin add attempt: chat=%s title=%r adder=%s", chat.id, chat.title, adder_id)
            owner_candidate = (
                await session.execute(select(User).where(User.telegram_id == adder_id))
            ).scalar_one_or_none()
            if owner_candidate is not None:
                try:
                    await bot.send_message(
                        owner_candidate.telegram_id,
                        "⚠️ <b>Admin rights required</b>\n\n"
                        f"You must be an administrator of <b>{chat.title or 'this group'}</b> to add me.\n\n"
                        "Please ask a group admin to add me, or use the 📢 <b>Channel</b> option instead.",
                    )
                except Exception:
                    log.warning("could not DM non-admin adder %s", owner_candidate.telegram_id)
            try:
                await bot.leave_chat(chat.id)
            except Exception:
                log.warning("could not leave chat %s after non-admin add", chat.id)
            return

    owner = (
        await session.execute(select(User).where(User.telegram_id == adder_id))
    ).scalar_one_or_none()
    if owner is None:
        return

    dest, is_new = await _create_or_reactivate(session, owner, chat.id, chat.type, chat.title)

    if not is_new:
        age_seconds = 999.0
        if dest.created_at is not None:
            try:
                age_seconds = (utcnow() - dest.created_at).total_seconds()
            except Exception:
                pass
        if age_seconds >= 60:
            try:
                await bot.send_message(
                    owner.telegram_id,
                    f"✅ <b>Destination reactivated</b>\n\n{_title(dest)}\n\n"
                    f"Alerts will resume per its current filters.",
                )
            except Exception:
                log.warning("could not notify owner %s about reactivated destination", owner.telegram_id)
        return

    prefs = await _load_prefs(session, owner)
    if prefs is None:
        return

    # -------------------------------------------------------- merged prompt (T2 template)
    dest_title = dest.chat_title or dest.destination_type.title()
    trial_started = (
        dest.subscription_tier == "trial" and dest.trial_expires_at is not None
    )

    lines: list[str] = []

    if trial_started:
        lines.append(f"🎁 <b>{dest_title} connected — free trial started!</b>")
        lines.append("")
        lines.append(f"Alerts flow here ad-free for {settings.trial_days} days.")
        lines.append("After: 💳 Paid (ad-free) or 📢 Free + ad.")
        lines.append("Manage in 💳 Subscription anytime.")
    else:
        lines.append(f"✅ <b>{dest_title} connected</b>")

    lines.append("")
    lines.append(DIVIDER)
    lines.append("")
    lines.append("📋 <b>Personal filters that will apply:</b>")
    lines.append("")
    lines.append(_format_personal_summary_full(prefs, owner))
    lines.append("")
    lines.append(DIVIDER)
    lines.append("")
    lines.append("Choose how alerts should work here:")

    prompt_text = "\n".join(lines)

    try:
        await bot.send_message(
            owner.telegram_id,
            prompt_text,
            reply_markup=_t2b_prompt_kb(dest.id),
        )
    except Exception:
        log.warning("could not notify owner %s about new destination", owner.telegram_id)