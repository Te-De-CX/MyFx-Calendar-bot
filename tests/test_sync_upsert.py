"""DB-level tests for the upsert and notification-invalidation pipeline.

Requires live Postgres with the 'econalert' database and schema applied
(run the bot once to create the tables, or run init_models()).

Run: pytest tests/test_sync_upsert.py -v
"""

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.db.base import SessionFactory
from app.db.models import EconomicEvent, Notification
from app.db.repo import (
    delete_pending_notifications_for_event,
    upsert_events,
)


def _event_row(ext_id: str, event_time: datetime, **kw):
    base = {
        "external_id": ext_id,
        "event_name": "Test Event",
        "impact": "high",
        "event_time": event_time,
        "country": "United States",
        "currency": "USD",
        "forecast": None,
        "previous": "3.4",
        "actual": None,
        "unit": "%",
        "source": "financecalendar",
        "symbol": None,
    }
    base.update(kw)
    return base


@pytest_asyncio.fixture
async def cleanup():
    async with SessionFactory() as s:
        await s.execute(delete(EconomicEvent).where(EconomicEvent.external_id.like("test_%")))
        await s.commit()
    yield
    async with SessionFactory() as s:
        await s.execute(delete(EconomicEvent).where(EconomicEvent.external_id.like("test_%")))
        await s.commit()


@pytest.mark.asyncio
async def test_insert_then_update_no_duplicates(cleanup):
    t = datetime.now(timezone.utc) + timedelta(hours=2)
    async with SessionFactory() as s:
        ins, upd, changed = await upsert_events(s, [_event_row("test_a", t)])
        assert ins == 1 and upd == 0 and changed == []

    async with SessionFactory() as s:
        ins, upd, changed = await upsert_events(
            s, [_event_row("test_a", t, event_name="Test Event (updated)")]
        )
        assert ins == 0 and upd == 1 and changed == []

    async with SessionFactory() as s:
        rows = (await s.execute(
            select(EconomicEvent).where(EconomicEvent.external_id == "test_a")
        )).scalars().all()
        assert len(rows) == 1
        assert rows[0].event_name == "Test Event (updated)"


@pytest.mark.asyncio
async def test_event_time_change_is_reported(cleanup):
    t1 = datetime.now(timezone.utc) + timedelta(hours=2)
    t2 = t1 + timedelta(minutes=30)
    async with SessionFactory() as s:
        await upsert_events(s, [_event_row("test_b", t1)])

    async with SessionFactory() as s:
        ins, upd, changed = await upsert_events(s, [_event_row("test_b", t2)])
        assert upd == 1
        assert len(changed) == 1


@pytest.mark.asyncio
async def test_actual_only_moves_forward(cleanup):
    t = datetime.now(timezone.utc) + timedelta(hours=2)
    async with SessionFactory() as s:
        await upsert_events(s, [_event_row("test_c", t, actual=None)])

    async with SessionFactory() as s:
        await upsert_events(s, [_event_row("test_c", t, actual="3.7")])

    async with SessionFactory() as s:
        await upsert_events(s, [_event_row("test_c", t, actual=None)])
        ev = (await s.execute(
            select(EconomicEvent).where(EconomicEvent.external_id == "test_c")
        )).scalar_one()
        assert ev.actual == "3.7"


@pytest.mark.asyncio
async def test_pending_notifications_deleted_for_rescheduled_event(cleanup):
    from app.db.models import Destination, User

    t1 = datetime.now(timezone.utc) + timedelta(hours=2)

    async with SessionFactory() as s:
        await upsert_events(s, [_event_row("test_d", t1)])
        ev = (await s.execute(
            select(EconomicEvent).where(EconomicEvent.external_id == "test_d")
        )).scalar_one()
        ev_id = ev.id

        dest = (await s.execute(select(Destination).limit(1))).scalar_one_or_none()
        if dest is None:
            user = (await s.execute(select(User).limit(1))).scalar_one_or_none()
            if user is None:
                pytest.skip("no users in DB — cannot run this test")
            dest = Destination(
                owner_id=user.id,
                telegram_chat_id=0,
                chat_type="private",
                destination_type="personal",
                chat_title="test",
            )
            s.add(dest)
            await s.commit()
        dest_id = dest.id

        s.add(Notification(
            dedup_key=f"test_pending_{ev_id}",
            event_id=ev_id, destination_id=dest_id,
            notification_type="30m",
            scheduled_for=t1 - timedelta(minutes=30),
            status="pending",
        ))
        s.add(Notification(
            dedup_key=f"test_sent_{ev_id}",
            event_id=ev_id, destination_id=dest_id,
            notification_type="1h",
            scheduled_for=t1 - timedelta(hours=1),
            status="sent",
        ))
        await s.commit()

    async with SessionFactory() as s:
        deleted = await delete_pending_notifications_for_event(s, ev_id)
        assert deleted == 1

    async with SessionFactory() as s:
        await s.execute(delete(Notification).where(Notification.dedup_key.like("test_%")))
        await s.commit()

    async with SessionFactory() as s:
        remaining = (await s.execute(
            select(Notification).where(Notification.event_id == ev_id)
        )).scalars().all()
        assert len(remaining) == 0