import asyncio
import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter, TelegramAPIError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import get_settings
from app.constants import (
    DIVIDER,
    INSTRUMENT_PRIORITY,
    SESSION_PRE_ALERT_MINUTES,
    TRADING_SESSIONS_BY_KEY,
)
from app.db.base import SessionFactory
from app.db.models import Destination, EconomicEvent, Notification, User, UserPreference
from app.db.repo import claim_pending_notifications, events_between
from app.services import matching
from app.services.renderer import (
    render_alert,
    render_grouped_alert,
    render_grouped_release,
    render_grouped_result,
    render_release,
    render_result,
    render_session,
)
from app.services.sync import refresh_recent_actuals, sync_future_calendar
from app.utils.timezones import fmt_time, resolve_tz, utcnow

log = logging.getLogger(__name__)
settings = get_settings()

# Session notifications older than this are skipped rather than sent late.
SESSION_STALENESS_LIMIT_SECONDS = 600

# Event notification types that can be batched together when they fire in
# the same minute for the same destination. Sessions and teasers are always
# sent individually.
BATCHABLE_NOTIFICATION_TYPES = {"1h", "30m", "15m", "5m", "release", "result"}


class NotificationScheduler:
    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._tick_task: asyncio.Task | None = None
        self._sync_task: asyncio.Task | None = None
        self._actual_task: asyncio.Task | None = None
        self._running = False
        self._last_sync: datetime | None = None

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._running = True
        self._tick_task = asyncio.create_task(self._tick_loop(), name="scheduler-tick")
        self._sync_task = asyncio.create_task(self._sync_loop(), name="scheduler-sync")
        self._actual_task = asyncio.create_task(self._actual_loop(), name="scheduler-actual")

    async def stop(self) -> None:
        self._running = False
        for task in (self._tick_task, self._sync_task, self._actual_task):
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    # ------------------------------------------------------------ loops
    async def _sync_loop(self) -> None:
        while self._running:
            try:
                async with SessionFactory() as session:
                    await sync_future_calendar(session)
                self._last_sync = utcnow()
            except Exception:
                log.exception("future calendar sync failed")
            await asyncio.sleep(settings.event_sync_interval)

    async def _actual_loop(self) -> None:
        while self._running:
            try:
                async with SessionFactory() as session:
                    await refresh_recent_actuals(session)
            except Exception:
                log.exception("actual refresh failed")
            await asyncio.sleep(settings.actual_refresh_interval)

    async def _tick_loop(self) -> None:
        while self._running:
            try:
                await self.tick()
            except Exception:
                log.exception("scheduler tick failed")
            await asyncio.sleep(settings.scheduler_tick)

    # ------------------------------------------------------------ core
    async def tick(self) -> None:
        now = utcnow()
        async with SessionFactory() as session:
            await self._materialize_events(session, now)
            await self._materialize_sessions(session, now)
            await self._materialize_teasers(session, now)
            pending = await claim_pending_notifications(session, now)
            await self._dispatch(session, pending, now)

    async def _materialize_events(self, session, now: datetime) -> None:
        horizon = now + timedelta(minutes=settings.materialize_horizon_min)
        upcoming = await events_between(session, now - timedelta(minutes=10), horizon)

        result_window_start = now - timedelta(hours=settings.result_lookback_hours)
        released_with_actual = await self._released_with_actual(
            session, result_window_start, now
        )

        if not upcoming and not released_with_actual:
            return

        destinations = await self._load_destinations(session)
        if not destinations:
            return

        rows: list[dict] = []

        for destination, prefs, tz in destinations:
            config = matching.resolve(destination, prefs, tz)
            offsets = matching.enabled_timing_offsets(config)

            if offsets:
                for event in upcoming:
                    if not matching.event_matches(event, config):
                        continue
                    for timing_key, minutes in offsets:
                        fire_at = event.event_time - timedelta(minutes=minutes)
                        if fire_at > now + timedelta(seconds=settings.scheduler_tick):
                            continue
                        if fire_at < now - timedelta(minutes=10):
                            continue
                        rows.append({
                            "dedup_key": f"evt:{event.id}:{destination.id}:{timing_key}",
                            "event_id": event.id,
                            "destination_id": destination.id,
                            "notification_type": timing_key,
                            "scheduled_for": fire_at,
                            "status": "pending",
                        })

            if "release" not in config.timings:
                continue
            for event in released_with_actual:
                if not matching.event_matches(event, config):
                    continue
                rows.append({
                    "dedup_key": f"evt:{event.id}:{destination.id}:result",
                    "event_id": event.id,
                    "destination_id": destination.id,
                    "notification_type": "result",
                    "scheduled_for": now,
                    "status": "pending",
                })

        await self._insert_ignore(session, rows)

    async def _released_with_actual(
        self, session, start: datetime, end: datetime
    ) -> list[EconomicEvent]:
        stmt = (
            select(EconomicEvent)
            .where(
                EconomicEvent.event_time >= start,
                EconomicEvent.event_time <= end,
                EconomicEvent.actual.is_not(None),
            )
        )
        return list((await session.execute(stmt)).scalars().all())

    async def _materialize_sessions(self, session, now: datetime) -> None:
        destinations = await self._load_destinations(session)
        if not destinations:
            return

        rows: list[dict] = []
        for destination, prefs, tz in destinations:
            config = matching.resolve(destination, prefs, tz)
            for session_def in matching.session_defs(config):
                opens_at = self._session_open(session_def, now)
                pre_at = opens_at - timedelta(minutes=SESSION_PRE_ALERT_MINUTES)

                for kind, fire_at in (("pre", pre_at), ("open", opens_at)):
                    if not (now - timedelta(minutes=5) <= fire_at <= now + timedelta(seconds=settings.scheduler_tick)):
                        continue
                    rows.append({
                        "dedup_key": f"ses:{session_def.key}:{opens_at.date().isoformat()}:{destination.id}:{kind}",
                        "event_id": None,
                        "destination_id": destination.id,
                        "notification_type": f"session_{session_def.key}_{kind}",
                        "scheduled_for": fire_at,
                        "status": "pending",
                    })

        await self._insert_ignore(session, rows)

    async def _materialize_teasers(self, session, now: datetime) -> None:
        """Daily stats preview for gate-state users.

        Fires once per user per day when their local hour equals
        teaser_send_hour. Stops after teaser_max_days from user creation.
        """
        cutoff = now - timedelta(days=settings.teaser_max_days)

        stmt = (
            select(User, Destination)
            .join(Destination, Destination.owner_id == User.id)
            .where(
                User.is_blocked.is_(False),
                User.onboarded_at.is_(None),
                User.onboarding_step == "gate",
                User.created_at > cutoff,
                Destination.destination_type == "personal",
                Destination.is_active.is_(True),
            )
        )
        results = (await session.execute(stmt)).all()
        if not results:
            return

        rows: list[dict] = []
        for user, destination in results:
            user_tz = resolve_tz(user.timezone)
            now_local = now.astimezone(user_tz)

            if now_local.hour != settings.teaser_send_hour:
                continue

            date_iso = now_local.date().isoformat()
            rows.append({
                "dedup_key": f"teaser:{user.id}:{date_iso}",
                "event_id": None,
                "destination_id": destination.id,
                "notification_type": "daily_teaser",
                "scheduled_for": now,
                "status": "pending",
            })

        await self._insert_ignore(session, rows)

    @staticmethod
    def _session_open(session_def, now: datetime) -> datetime:
        """Return the next occurrence of the session's open time.

        Rolls to tomorrow only if the computed time is more than 5 minutes
        in the past (mirrors the materialization look-back window). This
        handles all four sessions uniformly.
        """
        base = now.astimezone(timezone.utc)
        candidate = base.replace(
            hour=session_def.open_utc_hour,
            minute=session_def.open_utc_minute,
            second=0,
            microsecond=0,
        )
        if candidate < base - timedelta(minutes=5):
            candidate += timedelta(days=1)
        return candidate

    # ------------------------------------------------------------ dispatch
    async def _dispatch(self, session, pending: list[Notification], now: datetime) -> None:
        """Dispatch pending notifications, batching event alerts that fire
        for the same destination + timing in the same minute.

        Sessions and teasers go through the single-message path. Event alerts
        of size 1 also go through the single path — the grouped renderer only
        activates for 2+ events.
        """
        if not pending:
            return

        groups: dict[tuple, list[Notification]] = {}
        singles: list[Notification] = []

        for n in pending:
            if n.notification_type in BATCHABLE_NOTIFICATION_TYPES:
                minute_key = n.scheduled_for.replace(second=0, microsecond=0)
                key = (n.destination_id, n.notification_type, minute_key)
                groups.setdefault(key, []).append(n)
            else:
                singles.append(n)

        # Non-batchable types (sessions, teasers)
        for notification in singles:
            try:
                await self._send_one(session, notification, now)
            except Exception as exc:
                log.exception("dispatch failed for notification %s", notification.id)
                notification.status = "failed"
                notification.error = str(exc)[:500]
                await session.commit()

        # Batchable types: single path for size 1, grouped path for size 2+
        for key, group in groups.items():
            if len(group) == 1:
                try:
                    await self._send_one(session, group[0], now)
                except Exception as exc:
                    log.exception("dispatch failed for notification %s", group[0].id)
                    group[0].status = "failed"
                    group[0].error = str(exc)[:500]
                    await session.commit()
            else:
                try:
                    await self._send_group(session, group, now)
                except Exception as exc:
                    log.exception(
                        "group dispatch failed for destination=%s type=%s: %s",
                        key[0], key[1], exc,
                    )
                    for n in group:
                        n.status = "failed"
                        n.error = str(exc)[:500]
                    await session.commit()

    async def _send_group(
        self, session, notifications: list[Notification], now: datetime
    ) -> None:
        """Send one grouped message for N notifications sharing a destination
        and timing. Guard checks are evaluated against the group's first
        notification — all group members share destination_id."""
        first = notifications[0]
        destination = await session.get(Destination, first.destination_id)
        if destination is None or not destination.is_active:
            for n in notifications:
                n.status = "skipped"
            await session.commit()
            return

        owner = await session.get(User, destination.owner_id)
        prefs = (
            await session.execute(
                select(UserPreference).where(UserPreference.user_id == destination.owner_id)
            )
        ).scalar_one_or_none()

        if owner is None or prefs is None or owner.is_blocked:
            for n in notifications:
                n.status = "skipped"
            await session.commit()
            return

        if not owner.is_onboarded:
            for n in notifications:
                n.status = "skipped"
                n.error = "user not onboarded"
            await session.commit()
            return

        tz = destination.settings.get("timezone", owner.timezone)
        config = matching.resolve(destination, prefs, tz)
        text, to_send = await self._build_group_text(session, notifications, config, tz)

        if text is None or not to_send:
            await session.commit()
            return

        try:
            await self.bot.send_message(destination.telegram_chat_id, text)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            try:
                await self.bot.send_message(destination.telegram_chat_id, text)
            except TelegramAPIError as retry_exc:
                for n in to_send:
                    n.status = "failed"
                    n.error = str(retry_exc)[:500]
                    n.attempts += 1
                await session.commit()
                return
        except TelegramForbiddenError:
            destination.is_active = False
            for n in to_send:
                n.status = "failed"
                n.error = "bot removed or blocked"
                n.attempts += 1
            await session.commit()
            return
        except TelegramAPIError as exc:
            for n in to_send:
                n.status = "failed"
                n.error = str(exc)[:500]
                n.attempts += 1
            await session.commit()
            return

        for n in to_send:
            n.status = "sent"
            n.sent_at = now
            n.attempts += 1
        await session.commit()

    async def _build_group_text(
        self, session, notifications: list[Notification], config, tz: str
    ) -> tuple[str | None, list[Notification]]:
        """Build the grouped message text.

        Returns (text, included_notifications). Notifications excluded from
        the message (missing event, result without actual) are marked skipped
        in-place — caller commits once on the shared session.

        Falls back to single-event rendering if only one notification survives.
        """
        ntype = notifications[0].notification_type

        events_with_notifs: list[tuple[EconomicEvent, Notification]] = []
        for n in notifications:
            if n.event_id is None:
                n.status = "skipped"
                n.error = "grouped notification without event_id"
                continue
            event = await session.get(EconomicEvent, n.event_id)
            if event is None:
                n.status = "skipped"
                n.error = "event not found"
                continue
            if ntype == "result" and not event.has_actual:
                n.status = "skipped"
                n.error = "no actual at dispatch time"
                continue
            events_with_notifs.append((event, n))

        if not events_with_notifs:
            return None, []

        events = [e for e, _ in events_with_notifs]
        to_send = [n for _, n in events_with_notifs]
        relevance = _merge_relevance(events, config)

        # Fallback to single-event format when only one survived filtering
        if len(events) == 1:
            event = events[0]
            if ntype == "release":
                return render_release(event, relevance, tz), to_send
            if ntype == "result":
                return render_result(event, relevance, tz), to_send
            return render_alert(event, ntype, relevance, tz), to_send

        if ntype == "release":
            return render_grouped_release(events, relevance, tz), to_send
        if ntype == "result":
            return render_grouped_result(events, relevance, tz), to_send
        return render_grouped_alert(events, ntype, relevance, tz), to_send

    async def _send_one(self, session, notification: Notification, now: datetime) -> None:
        destination = await session.get(Destination, notification.destination_id)
        if destination is None or not destination.is_active:
            notification.status = "skipped"
            await session.commit()
            return

        owner = await session.get(User, destination.owner_id)
        prefs = (
            await session.execute(
                select(UserPreference).where(UserPreference.user_id == destination.owner_id)
            )
        ).scalar_one_or_none()

        if owner is None or prefs is None or owner.is_blocked:
            notification.status = "skipped"
            await session.commit()
            return

        if not owner.is_onboarded and notification.notification_type != "daily_teaser":
            notification.status = "skipped"
            notification.error = "user not onboarded"
            await session.commit()
            return

        if notification.notification_type.startswith("session_"):
            age = (now - notification.scheduled_for).total_seconds()
            if age > SESSION_STALENESS_LIMIT_SECONDS:
                notification.status = "skipped"
                notification.error = f"stale session notification ({age:.0f}s old)"
                await session.commit()
                return

        tz = destination.settings.get("timezone", owner.timezone)
        config = matching.resolve(destination, prefs, tz)
        text = await self._build_text(session, notification, config, tz)

        if text is None:
            return

        try:
            await self.bot.send_message(destination.telegram_chat_id, text)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            await self.bot.send_message(destination.telegram_chat_id, text)
        except TelegramForbiddenError:
            destination.is_active = False
            notification.status = "failed"
            notification.error = "bot removed or blocked"
            notification.attempts += 1
            await session.commit()
            return
        except TelegramAPIError as exc:
            notification.status = "failed"
            notification.error = str(exc)[:500]
            notification.attempts += 1
            await session.commit()
            return

        notification.status = "sent"
        notification.sent_at = now
        notification.attempts += 1
        await session.commit()

    async def _build_text(self, session, notification: Notification, config, tz) -> str | None:
        ntype = notification.notification_type

        if ntype == "daily_teaser":
            return await self._render_daily_teaser(session, notification, tz)

        if ntype.startswith("session_"):
            parts = ntype.split("_")
            if len(parts) < 3:
                return None
            kind = parts[-1]
            session_key = "_".join(parts[1:-1])
            session_def = TRADING_SESSIONS_BY_KEY.get(session_key)
            if session_def is None:
                log.warning(
                    "unknown session key in notification %s: key=%r",
                    notification.id, session_key,
                )
                return None
            opens_at = notification.scheduled_for + (
                timedelta(minutes=SESSION_PRE_ALERT_MINUTES) if kind == "pre" else timedelta()
            )
            return render_session(session_def, opens_at, tz, pre=(kind == "pre"))

        if notification.event_id is None:
            return None

        event = await session.get(EconomicEvent, notification.event_id)
        if event is None:
            return None

        relevance = matching.relevant_instruments(event, config)

        if ntype == "result":
            if not event.has_actual:
                notification.status = "skipped"
                notification.error = "no actual at dispatch time"
                await session.commit()
                return None
            return render_result(event, relevance, tz)

        if ntype == "release":
            return render_release(event, relevance, tz)

        return render_alert(event, ntype, relevance, tz)

    async def _render_daily_teaser(
        self, session, notification: Notification, tz: str
    ) -> str | None:
        destination = await session.get(Destination, notification.destination_id)
        if destination is None:
            return None
        user = await session.get(User, destination.owner_id)
        if user is None:
            return None

        user_tz = resolve_tz(user.timezone)
        now = utcnow()
        now_local = now.astimezone(user_tz)
        day_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)

        events = await events_between(session, day_start, day_end)
        events = [e for e in events if e.currency]

        today_str = now_local.strftime("%A, %d %b")

        if not events:
            return (
                "📊 <b>Daily Market Preview</b>\n"
                f"{today_str}\n\n"
                "Quiet day — no major releases scheduled.\n\n"
                f"{DIVIDER}\n\n"
                "🔒 <b>Your dashboard is still locked</b>\n\n"
                "Unlock full access — alerts, calendar, results:\n\n"
                f"📢 {settings.primary_channel_handle}"
            )

        high = sum(1 for e in events if e.impact == "high")
        medium = sum(1 for e in events if e.impact == "medium")
        low = sum(1 for e in events if e.impact == "low")

        lines = [
            "📊 <b>Daily Market Preview</b>",
            today_str,
            "",
            f"<b>{len(events)} releases scheduled today</b>",
            f"🔴 {high} high · 🟠 {medium} medium · 🟢 {low} low",
        ]

        upcoming = [e for e in events if e.event_time >= now]
        top = next((e for e in upcoming if e.impact == "high"), None)
        if top is None and upcoming:
            top = upcoming[0]

        if top is not None:
            time_str = fmt_time(top.event_time, user.timezone)
            facts = []
            if top.forecast:
                facts.append(f"Forecast {top.forecast}")
            if top.previous:
                facts.append(f"Previous {top.previous}")
            fact_str = " · ".join(facts)

            lines += [
                "",
                f"🔥 <b>Top event:</b> {top.currency or '—'} {top.event_name}",
            ]
            if fact_str:
                lines.append(f"🕐 {time_str} · {fact_str}")
            else:
                lines.append(f"🕐 {time_str}")

        lines += [
            "",
            DIVIDER,
            "",
            "🔒 <b>You're not receiving these alerts yet.</b>",
            "",
            "Unlock your dashboard to get real-time alerts, "
            "full calendars, and result notifications.",
            "",
            f"📢 {settings.primary_channel_handle}",
        ]

        return "\n".join(lines)

    # ------------------------------------------------------------ helpers
    async def _load_destinations(self, session):
        stmt = (
            select(Destination, UserPreference, User.timezone)
            .join(User, User.id == Destination.owner_id)
            .join(UserPreference, UserPreference.user_id == User.id)
            .where(
                Destination.is_active.is_(True),
                User.is_blocked.is_(False),
                User.onboarded_at.is_not(None),
            )
        )
        return list((await session.execute(stmt)).all())

    @staticmethod
    async def _insert_ignore(session, rows: list[dict]) -> None:
        if not rows:
            return
        stmt = pg_insert(Notification).values(rows).on_conflict_do_nothing(
            index_elements=["dedup_key"]
        )
        await session.execute(stmt)
        await session.commit()


def _merge_relevance(events: list[EconomicEvent], config) -> list[str]:
    """Union of relevant instruments across a group of events, ranked by
    INSTRUMENT_PRIORITY and capped at 6."""
    all_relevant: set[str] = set()
    for event in events:
        all_relevant.update(matching.relevant_instruments(event, config))
    priority = {inst: i for i, inst in enumerate(INSTRUMENT_PRIORITY)}
    return sorted(all_relevant, key=lambda x: priority.get(x, 99))[:6]