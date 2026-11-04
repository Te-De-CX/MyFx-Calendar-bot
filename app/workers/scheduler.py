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
    SESSION_PRE_ALERT_MINUTES,
    TRADING_SESSIONS_BY_KEY,
)
from app.db.base import SessionFactory
from app.db.models import Destination, EconomicEvent, Notification, User, UserPreference
from app.db.repo import claim_pending_notifications, events_between
from app.services import matching
from app.services.renderer import render_alert, render_release, render_result, render_session
from app.services.sync import refresh_recent_actuals, sync_future_calendar
from app.utils.timezones import fmt_time, resolve_tz, utcnow

log = logging.getLogger(__name__)
settings = get_settings()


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
                if opens_at is None:
                    continue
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
    def _session_open(session_def, now: datetime) -> datetime | None:
        base = now.astimezone(timezone.utc)
        candidate = base.replace(
            hour=session_def.open_utc_hour,
            minute=session_def.open_utc_minute,
            second=0,
            microsecond=0,
        )
        if session_def.key == "sydney" and base.hour >= 12:
            candidate += timedelta(days=1)
        elif candidate.date() != base.date() and session_def.key != "Sydney":
            candidate += timedelta(days=1)
        return candidate

    # ------------------------------------------------------------ dispatch
    async def _dispatch(self, session, pending: list[Notification], now: datetime) -> None:
        for notification in pending:
            try:
                await self._send_one(session, notification, now)
            except Exception:
                log.exception("dispatch failed for notification %s", notification.id)
                notification.status = "failed"
                notification.error = str(notification.id)[:500]
                await session.commit()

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

        # Gate guard: non-onboarded users may only receive daily teasers.
        if not owner.is_onboarded and notification.notification_type != "daily_teaser":
            notification.status = "skipped"
            notification.error = "user not onboarded"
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
            _, session_key, kind = ntype.split("_", 2)
            session_def = TRADING_SESSIONS_BY_KEY.get(session_key)
            if session_def is None:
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
        """Render the daily stats preview for gate-state users."""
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

        # Top upcoming event — prefer high impact, fall back to next upcoming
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
        """Only onboarded users' destinations are loaded.

        Gate-state users (onboarded_at IS NULL) are excluded here, so no
        real alerts are created for them. They only receive daily teasers,
        which are created by _materialize_teasers and guarded in _send_one.
        """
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