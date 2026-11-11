from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Destination, EconomicEvent, Notification, SyncState, User, UserPreference,
)


# ------------------------------------------------------------------ users
async def get_or_create_user(session: AsyncSession, tg_user) -> User:
    stmt = select(User).where(User.telegram_id == tg_user.id)
    user = (await session.execute(stmt)).scalar_one_or_none()
    if user:
        if user.username != tg_user.username or user.first_name != tg_user.first_name:
            user.username = tg_user.username
            user.first_name = tg_user.first_name
        return user

    user = User(
        telegram_id=tg_user.id,
        username=tg_user.username,
        first_name=tg_user.first_name,
        language_code=tg_user.language_code,
    )
    session.add(user)
    await session.flush()

    session.add(UserPreference(user_id=user.id))
    session.add(
        Destination(
            owner_id=user.id,
            telegram_chat_id=tg_user.id,
            chat_type="private",
            destination_type="personal",
            chat_title="Personal chat",
            settings={"inherit": True},
        )
    )
    await session.commit()
    await session.refresh(user)
    return user


async def get_user_by_id(session: AsyncSession, user_id: int) -> User | None:
    return (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()


# ------------------------------------------------------------------ events
async def upsert_events(
    session: AsyncSession, rows: list[dict]
) -> tuple[int, int, list[int]]:
    """Insert new events, update existing ones.

    Returns (inserted, updated, time_changed_event_ids). The third value
    lists events whose event_time was moved by this sync — callers should
    cancel their pending notifications so the scheduler rebuilds them.
    """
    if not rows:
        return 0, 0, []

    inserted = updated = 0
    time_changed_ids: list[int] = []

    for row in rows:
        stmt = (
            pg_insert(EconomicEvent)
            .values(**row)
            .on_conflict_do_nothing(index_elements=["external_id"])
        )
        result = await session.execute(stmt)
        if result.rowcount:
            inserted += 1
            continue

        event = (
            await session.execute(
                select(EconomicEvent).where(EconomicEvent.external_id == row["external_id"])
            )
        ).scalar_one_or_none()
        if event is None:
            continue

        changed = False
        time_changed = False

        for field in (
            "event_name", "impact", "event_time",
            "forecast", "previous", "unit", "symbol", "country",
            "currency",
        ):
            new_value = row.get(field)
            if new_value is None:
                continue
            if getattr(event, field) != new_value:
                if field == "event_time":
                    time_changed = True
                setattr(event, field, new_value)
                changed = True

        # actual only ever moves forward from null -> value
        if row.get("actual") and not event.actual:
            event.actual = row["actual"]
            changed = True

        if changed:
            updated += 1
            if time_changed:
                time_changed_ids.append(event.id)

    await session.commit()
    return inserted, updated, time_changed_ids


async def delete_pending_notifications_for_event(
    session: AsyncSession, event_id: int
) -> int:
    """Drop unsent notifications for an event whose release_time moved.

    Sent notifications stay as history; only pending ones are removed so
    the scheduler re-materializes them with the new schedule.
    """
    stmt = delete(Notification).where(
        Notification.event_id == event_id,
        Notification.status == "pending",
    )
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0


async def get_event_by_external_id(
    session: AsyncSession, external_id: str
) -> EconomicEvent | None:
    return (
        await session.execute(
            select(EconomicEvent).where(EconomicEvent.external_id == external_id)
        )
    ).scalar_one_or_none()


async def events_between(
    session: AsyncSession, start: datetime, end: datetime, impacts: list[str] | None = None
) -> list[EconomicEvent]:
    stmt = (
        select(EconomicEvent)
        .where(EconomicEvent.event_time >= start, EconomicEvent.event_time <= end)
        .order_by(EconomicEvent.event_time)
    )
    if impacts:
        stmt = stmt.where(EconomicEvent.impact.in_(impacts))
    return list((await session.execute(stmt)).scalars().all())


# ------------------------------------------------------------------ destinations
async def active_destinations(session: AsyncSession) -> list[Destination]:
    stmt = (
        select(Destination)
        .join(User, User.id == Destination.owner_id)
        .where(Destination.is_active.is_(True), User.is_blocked.is_(False))
    )
    return list((await session.execute(stmt)).scalars().all())


async def destinations_for_owner(session: AsyncSession, owner_id: int) -> list[Destination]:
    stmt = select(Destination).where(Destination.owner_id == owner_id).order_by(Destination.id)
    return list((await session.execute(stmt)).scalars().all())


async def get_destination(session: AsyncSession, destination_id: int) -> Destination | None:
    return (
        await session.execute(select(Destination).where(Destination.id == destination_id))
    ).scalar_one_or_none()


# ------------------------------------------------------------------ notifications
async def claim_pending_notifications(
    session: AsyncSession, now: datetime, limit: int = 200
) -> list[Notification]:
    stmt = (
        select(Notification)
        .where(Notification.status == "pending", Notification.scheduled_for <= now)
        .order_by(Notification.scheduled_for)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return list((await session.execute(stmt)).scalars().all())


# ------------------------------------------------------------------ sync state
async def get_sync_state(session: AsyncSession, key: str) -> dict | None:
    row = await session.get(SyncState, key)
    return dict(row.value) if row else None


async def set_sync_state(session: AsyncSession, key: str, value: dict) -> None:
    stmt = (
        pg_insert(SyncState)
        .values(key=key, value=value)
        .on_conflict_do_update(
            index_elements=["key"],
            set_={"value": value, "updated_at": func.now()},
        )
    )
    await session.execute(stmt)
    await session.commit()