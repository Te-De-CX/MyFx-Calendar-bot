from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Destination, EconomicEvent, Notification, Payment,
    PlatformSettings, SubscriptionPlan, SyncState, User, UserPreference,
)
from app.utils.timezones import utcnow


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


async def upsert_events(
    session: AsyncSession, rows: list[dict]
) -> tuple[int, int, list[int]]:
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


async def get_platform_settings(session: AsyncSession) -> PlatformSettings | None:
    return await session.get(PlatformSettings, 1)


async def update_platform_settings(
    session: AsyncSession, **fields
) -> PlatformSettings | None:
    ps = await session.get(PlatformSettings, 1)
    if ps is None:
        return None
    for k, v in fields.items():
        if hasattr(ps, k):
            setattr(ps, k, v)
    await session.commit()
    await session.refresh(ps)
    return ps


# ------------------------------------------------------------------ payments
async def create_pending_payment(
    session: AsyncSession,
    *,
    user_id: int,
    dest_id: int,
    plan_id: int,
    amount_cents: int,
    currency: str,
    payment_method: str,
    expires_at: datetime,
) -> Payment:
    payment = Payment(
        user_id=user_id,
        destination_id=dest_id,
        plan_id=plan_id,
        amount_cents=amount_cents,
        currency=currency,
        payment_method=payment_method,
        status="pending",
        expires_at=expires_at,
    )
    session.add(payment)
    await session.commit()
    await session.refresh(payment)
    return payment


async def get_payment(session: AsyncSession, payment_id: int) -> Payment | None:
    return await session.get(Payment, payment_id)


async def cancel_prior_pending(session: AsyncSession, dest_id: int) -> int:
    stmt = (
        update(Payment)
        .where(Payment.destination_id == dest_id, Payment.status == "pending")
        .values(status="cancelled")
    )
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount or 0


async def mark_payment_awaiting_admin(
    session: AsyncSession, payment_id: int, tx_hash: str
) -> Payment | None:
    payment = await session.get(Payment, payment_id)
    if payment is None or payment.status != "pending":
        return None
    payment.status = "awaiting_admin"
    payment.external_tx_id = tx_hash
    await session.commit()
    await session.refresh(payment)
    return payment


async def confirm_payment_and_upgrade(
    session: AsyncSession, payment_id: int, admin_user_id: int
) -> Payment | None:
    payment = await session.get(Payment, payment_id)
    if payment is None or payment.status != "awaiting_admin":
        return None
    plan = await session.get(SubscriptionPlan, payment.plan_id)
    dest = await session.get(Destination, payment.destination_id)
    if plan is None or dest is None:
        return None

    now = utcnow()
    payment.status = "confirmed"
    payment.confirmed_at = now
    payment.confirmed_by_admin_id = admin_user_id

    # Extend existing active subscription rather than overwriting it.
    # If the destination currently has paid time remaining (paid_until > now),
    # stack the new plan's duration on top of the remaining time. Otherwise
    # start fresh from now (covers new subscriptions and expired subscriptions
    # that were in the grace window).
    base = now
    if dest.paid_until and dest.paid_until > now:
        base = dest.paid_until
    dest.subscription_tier = "paid"
    dest.paid_until = base + timedelta(days=plan.duration_days)
    dest.plan_id = plan.id

    await session.commit()
    await session.refresh(payment)
    return payment


async def reject_payment(
    session: AsyncSession, payment_id: int, admin_user_id: int, reason: str
) -> Payment | None:
    payment = await session.get(Payment, payment_id)
    if payment is None or payment.status != "awaiting_admin":
        return None
    payment.status = "rejected"
    payment.rejection_reason = reason
    payment.confirmed_by_admin_id = admin_user_id
    await session.commit()
    await session.refresh(payment)
    return payment


async def expire_stale_payments(
    session: AsyncSession, now: datetime
) -> list[Payment]:
    """Mark pending/awaiting_admin payments past expires_at as expired.
    Returns the list of expired payments for notification."""
    stmt = (
        select(Payment)
        .where(
            Payment.status.in_(("pending", "awaiting_admin")),
            Payment.expires_at.is_not(None),
            Payment.expires_at <= now,
        )
        .with_for_update(skip_locked=True)
    )
    payments = list((await session.execute(stmt)).scalars().all())
    if not payments:
        return []
    for p in payments:
        p.status = "expired"
    await session.commit()
    return payments