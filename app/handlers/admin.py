"""Admin dashboard — gated by the is_admin flag."""

import logging
from datetime import timedelta

from aiogram import F, Router
from aiogram.types import Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.constants import BTN, DIVIDER
from app.db.models import Destination, EconomicEvent, Notification, User
from app.utils.timezones import utcnow

log = logging.getLogger(__name__)
router = Router(name="admin")
settings = get_settings()


@router.message(F.text == BTN.ADMIN)
async def admin_dashboard(message: Message, session: AsyncSession, is_admin: bool) -> None:
    if not is_admin:
        log.warning(
            "non-admin tapped Admin button: user_id=%s",
            message.from_user.id if message.from_user else "?",
        )
        await message.answer("Not authorised.")
        return

    now = utcnow()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_ahead = now + timedelta(hours=24)

    total_users = (await session.execute(select(func.count(User.id)))).scalar_one()
    active_users = (
        await session.execute(
            select(func.count(User.id)).where(User.is_blocked.is_(False))
        )
    ).scalar_one()
    onboarded_users = (
        await session.execute(
            select(func.count(User.id)).where(User.onboarded_at.is_not(None))
        )
    ).scalar_one()

    total_dest = (await session.execute(select(func.count(Destination.id)))).scalar_one()
    active_dest = (
        await session.execute(
            select(func.count(Destination.id)).where(Destination.is_active.is_(True))
        )
    ).scalar_one()
    channels = (
        await session.execute(
            select(func.count(Destination.id)).where(
                Destination.destination_type == "channel",
                Destination.is_active.is_(True),
            )
        )
    ).scalar_one()
    groups = (
        await session.execute(
            select(func.count(Destination.id)).where(
                Destination.destination_type == "group",
                Destination.is_active.is_(True),
            )
        )
    ).scalar_one()

    total_events = (await session.execute(select(func.count(EconomicEvent.id)))).scalar_one()
    upcoming_24h = (
        await session.execute(
            select(func.count(EconomicEvent.id)).where(
                EconomicEvent.event_time >= now,
                EconomicEvent.event_time <= day_ahead,
            )
        )
    ).scalar_one()
    with_actual = (
        await session.execute(
            select(func.count(EconomicEvent.id)).where(
                EconomicEvent.actual.is_not(None)
            )
        )
    ).scalar_one()

    sent_today = (
        await session.execute(
            select(func.count(Notification.id)).where(
                Notification.status == "sent",
                Notification.sent_at >= day_start,
            )
        )
    ).scalar_one()
    pending = (
        await session.execute(
            select(func.count(Notification.id)).where(Notification.status == "pending")
        )
    ).scalar_one()
    failed_total = (
        await session.execute(
            select(func.count(Notification.id)).where(Notification.status == "failed")
        )
    ).scalar_one()

    await message.answer(
        "🛠 <b>ADMIN DASHBOARD</b>\n"
        "<i>Live snapshot · updates on each tap</i>\n\n"
        f"{DIVIDER}\n\n"
        f"👥 <b>Users</b>\n"
        f"   Total: {total_users}  ·  Active: {active_users}\n"
        f"   Onboarded: {onboarded_users}\n\n"
        f"📩 <b>Destinations</b>\n"
        f"   Active: {active_dest} / {total_dest} total\n"
        f"   Groups: {groups}  ·  Channels: {channels}\n\n"
        f"📅 <b>Events</b>\n"
        f"   Total: {total_events}  ·  Next 24h: {upcoming_24h}\n"
        f"   With actual: {with_actual}\n\n"
        f"📢 <b>Notifications</b>\n"
        f"   Sent today: {sent_today}\n"
        f"   Pending: {pending}\n"
        f"   Failed (all-time): {failed_total}\n\n"
        f"{DIVIDER}\n\n"
        f"⚙️ <b>Sync</b>\n"
        f"   Bulk calendar: every {settings.event_sync_interval // 3600}h\n"
        f"   Changes feed: every {settings.actual_refresh_interval // 60}m\n"
        f"   Scheduler tick: every {settings.scheduler_tick}s"
    )