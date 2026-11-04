import logging

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import BTN
from app.db.models import Destination, User
from app.keyboards.inline import back, destination_actions, destinations_menu

log = logging.getLogger(__name__)
router = Router(name="destinations")

CHAT_TYPE_MAP = {
    "group": "group",
    "supergroup": "group",
    "channel": "channel",
}


@router.message(F.text == BTN.DESTINATIONS)
async def list_destinations(message: Message, session: AsyncSession, user: User) -> None:
    rows = [
        (
            d.id,
            _title(d),
            d.is_active,
        )
        for d in user.destinations
    ]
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
    await call.message.edit_text(
        "📩 <b>DESTINATIONS</b>\n\n🟢 active  ⚪️ paused",
        reply_markup=destinations_menu(rows),
    )


@router.callback_query(F.data == "dst:add")
async def add_destination(call: CallbackQuery) -> None:
    await call.answer()
    await call.message.edit_text(
        "➕ <b>ADD DESTINATION</b>\n\n"
        "1. Add me to your Telegram group or channel\n"
        "2. Grant permission to send messages\n"
        "3. Promote me to admin if it's a channel\n\n"
        "I'll detect the destination automatically and confirm here.",
        reply_markup=back("dst:list"),
    )


@router.callback_query(F.data.startswith("dst:view:"))
async def view_destination(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return

    await call.answer()
    await call.message.edit_text(
        f"<b>{_title(dest)}</b>\n\n"
        f"Type: {dest.destination_type}\n"
        f"Chat ID: <code>{dest.telegram_chat_id}</code>\n"
        f"Status: {'🟢 active' if dest.is_active else '⚪️ paused'}\n"
        f"Filters: {'inherited from your preferences' if (dest.settings or {}).get('inherit', True) else 'custom'}",
        reply_markup=destination_actions(dest.id, dest.is_active),
    )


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
    await view_destination(call, session, user)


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


@router.callback_query(F.data.startswith("dst:filter:"))
async def filter_destination(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    dest_id = int(call.data.split(":")[2])
    dest = await _owned(session, user, dest_id)
    if dest is None:
        await call.answer("Destination not found", show_alert=True)
        return

    settings = dict(dest.settings or {})
    settings["inherit"] = not settings.get("inherit", True)
    dest.settings = settings
    await session.commit()

    await call.answer(
        "Now inheriting your preferences" if settings["inherit"] else "Custom filters enabled"
    )
    await view_destination(call, session, user)


# ------------------------------------------------------------ auto-detection
@router.my_chat_member()
async def on_bot_added(event: ChatMemberUpdated, session: AsyncSession, bot: Bot) -> None:
    """Fires when the bot is added to / removed from a group or channel."""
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

    if new_status not in {"member", "administrator"}:
        return
    if chat.type not in CHAT_TYPE_MAP:
        return

    dest = (
        await session.execute(
            select(Destination).where(Destination.telegram_chat_id == chat.id)
        )
    ).scalar_one_or_none()

    owner_id = event.from_user.id if event.from_user else None
    if owner_id is None:
        return

    owner = (
        await session.execute(select(User).where(User.telegram_id == owner_id))
    ).scalar_one_or_none()
    if owner is None:
        return

    if dest is None:
        dest = Destination(
            owner_id=owner.id,
            telegram_chat_id=chat.id,
            chat_type=chat.type,
            destination_type=CHAT_TYPE_MAP[chat.type],
            chat_title=chat.title,
            settings={"inherit": False, "impacts": ["high"], "timings": ["30m", "release"]},
        )
        session.add(dest)
    else:
        dest.owner_id = owner.id
        dest.is_active = True
        dest.chat_title = chat.title
    await session.commit()

    try:
        await bot.send_message(
            owner.telegram_id,
            f"✅ <b>Destination connected</b>\n\n{_title(dest)}\n\n"
            "Alerts will now be delivered here. Adjust filters under "
            "<b>📩 Destinations</b>.",
        )
    except Exception:
        log.warning("could not notify owner %s about new destination", owner.telegram_id)


# ------------------------------------------------------------ helpers
async def _owned(session: AsyncSession, user: User, dest_id: int) -> Destination | None:
    dest = await session.get(Destination, dest_id)
    if dest is None or dest.owner_id != user.id:
        return None
    return dest


def _title(dest: Destination) -> str:
    icon = {"personal": "👤", "group": "👥", "channel": "📢"}.get(dest.destination_type, "📩")
    return f"{icon} {dest.chat_title or dest.destination_type}"