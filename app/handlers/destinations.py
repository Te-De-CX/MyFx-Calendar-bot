import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    CallbackQuery, ChatMemberUpdated, InlineKeyboardButton, InlineKeyboardMarkup, Message,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import BTN
from app.db.models import Destination, User, UserPreference
from app.keyboards.inline import (
    add_destination_type_menu, back, destinations_menu,
)
from app.keyboards.reply import CHAT_PICKER_REQUEST_ID, chat_picker_keyboard, main_menu

log = logging.getLogger(__name__)
router = Router(name="destinations")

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


def _format_personal_summary(prefs: UserPreference) -> str:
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

    return (
        f"🎯 <b>{impacts}</b> impact\n"
        f"💱 <b>{following}</b>\n"
        f"⏰ <b>{timings}</b>"
    )


async def _create_or_reactivate(
    session: AsyncSession,
    owner: User,
    chat_id: int,
    chat_type: str,
    chat_title: str | None,
) -> tuple[Destination, bool]:
    """Create or reactivate a destination. Returns (dest, is_new).

    Shared by the manual-add path (my_chat_member) and the picker path
    (chat_shared). Reassigns owner on reactivation — matches the pre-existing
    on_bot_added behavior when a bot is removed and re-added by a different
    user.
    """
    existing = (
        await session.execute(
            select(Destination).where(Destination.telegram_chat_id == chat_id)
        )
    ).scalar_one_or_none()

    is_new = existing is None
    if is_new:
        dest = Destination(
            owner_id=owner.id,
            telegram_chat_id=chat_id,
            chat_type=chat_type,
            destination_type=CHAT_TYPE_MAP.get(chat_type, "group"),
            chat_title=chat_title,
            settings={"inherit": True},
        )
        session.add(dest)
    else:
        dest = existing
        dest.owner_id = owner.id
        dest.is_active = True
        dest.chat_title = chat_title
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
    """Render the T4-B destination detail view (state-aware)."""
    settings = dest.settings or {}
    is_personal = dest.destination_type == "personal"
    is_inherit = is_personal or settings.get("inherit", True)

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
        filter_label = "Inheriting from your personal preferences"
        filter_note = "<i>Updates automatically when you change preferences.</i>"
    else:
        impacts = ", ".join(
            k.title() for k in ("high", "medium", "low")
            if k in (settings.get("impacts") or [])
        ) or "—"
        filter_type = settings.get("filter_type", prefs.filter_type)
        if filter_type == "instrument":
            following = ", ".join(settings.get("instruments") or []) or "—"
        else:
            currencies = settings.get("currencies") or []
            if "__all__" in currencies:
                following = "All currencies"
            else:
                following = ", ".join(currencies) or "—"
        timings = ", ".join(settings.get("timings") or []) or "—"
        sessions = ", ".join(settings.get("sessions") or []) or "—"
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
    lines += [
        "",
        f"<b>Filters:</b> {filter_label}",
        filter_note,
        "",
        f"🎯 <b>Impact</b> · {impacts}",
        f"💱 <b>Following</b> · {following}",
        f"⏰ <b>Timings</b> · {timings}",
        f"🕐 <b>Sessions</b> · {sessions}",
    ]

    text = "\n".join(lines)

    buttons = []
    if not is_personal:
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
async def add_destination(call: CallbackQuery) -> None:
    await call.answer()
    try:
        await call.message.edit_text(
            "➕ <b>ADD DESTINATION</b>\n\n"
            "Choose the type of destination:",
            reply_markup=add_destination_type_menu(),
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


@router.callback_query(F.data == "dst:add:channel")
async def add_channel(call: CallbackQuery) -> None:
    await call.answer()
    try:
        await call.message.edit_text(
            "📢 <b>Add a Channel</b>\n\n"
            "Tap the button below. Telegram will open your channel list.\n\n"
            "When you select a channel, Telegram will ask you to:\n"
            "1. Add <b>MyFx Calendar</b> to the channel\n"
            "2. Grant <b>Post Messages</b> admin rights\n\n"
            "Approve both to complete setup.",
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise
    await call.message.answer(
        "Tap below to open the channel picker:",
        reply_markup=chat_picker_keyboard("channel"),
    )


@router.callback_query(F.data == "dst:add:group")
async def add_group(call: CallbackQuery) -> None:
    await call.answer()
    try:
        await call.message.edit_text(
            "👥 <b>Add a Group</b>\n\n"
            "Tap the button below. Telegram will open your group list.\n\n"
            "When you select a group, Telegram will ask you to add "
            "<b>MyFx Calendar</b>. Approve to complete setup.",
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise
    await call.message.answer(
        "Tap below to open the group picker:",
        reply_markup=chat_picker_keyboard("group"),
    )


# ---------------------------------------------------------------- chat_shared
@router.message(F.chat_shared)
async def handle_chat_shared(
    message: Message, session: AsyncSession, user: User, bot: Bot
) -> None:
    """Handle a chat selected via the native picker (KeyboardButtonRequestChat).

    Flow: user taps picker button → selects chat → approves adding bot
    → Telegram sends this message with ChatShared payload.
    """
    shared = message.chat_shared
    if shared is None or shared.request_id != CHAT_PICKER_REQUEST_ID:
        return

    is_admin = user.telegram_id in get_settings().admin_id_set
    chat_id = shared.chat_id

    # Bot couldn't be added / user denied the approval
    if not chat_id:
        await message.answer(
            "⚠️ <b>Couldn't complete setup</b>\n\n"
            "It looks like the bot wasn't added to the chat. "
            "Please try again and approve adding the bot.",
            reply_markup=main_menu(is_admin=is_admin),
        )
        return

    # Fetch chat info
    try:
        chat = await bot.get_chat(chat_id)
    except TelegramBadRequest as exc:
        log.warning("get_chat failed for chat_id=%s: %s", chat_id, exc)
        await message.answer(
            "⚠️ <b>Chat inaccessible</b>\n\n"
            "I can't access this chat. Please add me manually:\n\n"
            "1. Open the chat\n"
            "2. Add me as a member\n"
            "3. For channels: promote me to admin with "
            "<b>Post Messages</b> permission\n"
            "4. Come back and tap ➕ Add Destination again",
            reply_markup=main_menu(is_admin=is_admin),
        )
        return

    # Verify bot status matches chat type
    me = bot.me or await bot.get_me()
    try:
        bot_member = await bot.get_chat_member(chat_id, me.id)
    except TelegramBadRequest:
        bot_member = None

    if chat.type == "channel":
        if bot_member is None or bot_member.status not in {"administrator", "creator"}:
            await message.answer(
                "⚠️ <b>Admin rights required</b>\n\n"
                f"I need <b>Post Messages</b> admin rights in "
                f"<b>{chat.title or chat_id}</b>.\n\n"
                "Please:\n"
                "1. Open the channel\n"
                "2. Promote me to admin\n"
                "3. Grant <b>Post Messages</b> permission\n"
                "4. Come back and tap ➕ Add Destination again",
                reply_markup=main_menu(is_admin=is_admin),
            )
            return
    elif chat.type in {"group", "supergroup"}:
        if bot_member is None or bot_member.status not in {
            "member", "administrator", "creator",
        }:
            await message.answer(
                "⚠️ <b>Bot not in group</b>\n\n"
                f"I'm not a member of <b>{chat.title or chat_id}</b>.\n\n"
                "Please try again and approve adding me to the group.",
                reply_markup=main_menu(is_admin=is_admin),
            )
            return
    else:
        await message.answer(
            f"⚠️ Unsupported chat type: {chat.type}",
            reply_markup=main_menu(is_admin=is_admin),
        )
        return

    # Create or reactivate the destination
    dest, is_new = await _create_or_reactivate(
        session, user, chat.id, chat.type, chat.title,
    )

    # Reset the reply keyboard (removes the one-time picker keyboard)
    # and either send the T2-B prompt (if on_bot_added hasn't already done
    # so) or just confirm the picker selection.
    if is_new:
        prefs = await _load_prefs(session, user)
        if prefs is not None:
            await message.answer(
                f"✅ <b>Destination connected</b>\n\n"
                f"{_title(dest)}\n\n"
                f"Your personal filters currently:\n\n"
                f"{_format_personal_summary(prefs)}\n\n"
                f"How should alerts work in this destination?",
                reply_markup=_t2b_prompt_kb(dest.id),
            )
        await message.answer(
            "🏠 Dashboard",
            reply_markup=main_menu(is_admin=is_admin),
        )
    else:
        # on_bot_added already created the destination and sent T2-B.
        # Just reset the reply keyboard.
        await message.answer(
            "🏠 Dashboard",
            reply_markup=main_menu(is_admin=is_admin),
        )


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

    settings = dict(dest.settings or {})
    settings["inherit"] = True
    dest.settings = settings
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

    settings = dict(dest.settings or {})
    if not settings.get("impacts"):
        settings["impacts"] = [
            k for k, a in (
                ("high", "high_impact"), ("medium", "medium_impact"), ("low", "low_impact"),
            ) if getattr(prefs, a)
        ]
    if not settings.get("currencies"):
        settings["currencies"] = list(prefs.currencies or [])
    if not settings.get("instruments"):
        settings["instruments"] = list(prefs.instruments or [])
    if not settings.get("timings"):
        settings["timings"] = list(prefs.enabled_timings)
    if not settings.get("sessions"):
        settings["sessions"] = list(prefs.enabled_sessions)
    if not settings.get("filter_type"):
        settings["filter_type"] = prefs.filter_type
    settings["inherit"] = False
    dest.settings = settings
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
    """Fires when the bot is added to / removed from a group or channel.

    This handles both manual adds (user opens chat, searches for the bot,
    adds it) and picker adds (user selected the chat via chat_picker_keyboard).
    The picker path also fires chat_shared separately; handle_chat_shared
    just resets the reply keyboard in that case, since the destination is
    created here first.
    """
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

    owner_id = event.from_user.id if event.from_user else None
    if owner_id is None:
        return

    owner = (
        await session.execute(select(User).where(User.telegram_id == owner_id))
    ).scalar_one_or_none()
    if owner is None:
        return

    dest, is_new = await _create_or_reactivate(
        session, owner, chat.id, chat.type, chat.title,
    )

    if not is_new:
        try:
            await bot.send_message(
                owner.telegram_id,
                f"✅ <b>Destination reactivated</b>\n\n{_title(dest)}\n\n"
                f"Alerts will resume per its current filters.",
            )
        except Exception:
            log.warning(
                "could not notify owner %s about reactivated destination",
                owner.telegram_id,
            )
        return

    prefs = await _load_prefs(session, owner)
    if prefs is None:
        return

    prompt_text = (
        f"✅ <b>Destination connected</b>\n\n"
        f"{_title(dest)}\n\n"
        f"Your personal filters currently:\n\n"
        f"{_format_personal_summary(prefs)}\n\n"
        f"How should alerts work in this destination?"
    )

    try:
        await bot.send_message(
            owner.telegram_id,
            prompt_text,
            reply_markup=_t2b_prompt_kb(dest.id),
        )
    except Exception:
        log.warning(
            "could not notify owner %s about new destination",
            owner.telegram_id,
        )