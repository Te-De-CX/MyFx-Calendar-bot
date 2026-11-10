"""Sync layer between Finance Calendar and PostgreSQL.

Two functions:

  sync_future_calendar   — bulk future pull via /calendar with category filter
  refresh_recent_actuals — incremental actual-result detection via /changes

The countdown scheduler (app/workers/scheduler.py) never calls the provider
directly. It only reads event_time and actual from PostgreSQL. If the
provider is down, already-stored events continue to fire on schedule.

The /changes feed returns field-level diffs, not event snapshots. We only
act on records where field == "actual"; the new value lives at change["new"].

Cursor lifecycle:
  * On first run (or after a stale-cursor recovery), the state table holds
    only a `since` timestamp. The next poll uses `since=...`.
  * When the server returns a `next_cursor`, we save it and the next poll
    uses `cursor=...`. The `since` field is kept as a fallback.
  * If the server rotates its snapshot between polls, resuming from a
    stale `cursor` returns 409. We catch FinanceCalendarSnapshotStale,
    clear the saved state, seed a fresh `since=now-lookback`, and retry.
    If the retry also 409s, we give up for this cycle — the next 15-min
    tick starts from the clean state (no cursor, no since) and seeds again.
"""

import logging
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.repo import (
    delete_pending_notifications_for_event,
    get_event_by_external_id,
    get_sync_state,
    set_sync_state,
    upsert_events,
)
from app.services.financecalendar import (
    FinanceCalendarBudgetExhausted,
    FinanceCalendarClient,
    FinanceCalendarError,
    FinanceCalendarRateLimited,
    FinanceCalendarSnapshotStale,
    normalize_event,
)
from app.utils.timezones import utcnow

log = logging.getLogger(__name__)
settings = get_settings()

CHANGES_CURSOR_KEY = "financecalendar_changes"


# ---------------------------------------------------------------- future
async def sync_future_calendar(
    session: AsyncSession, *, days_ahead: int | None = None
) -> tuple[int, int]:
    """Bulk pull of upcoming economic calendar events.

    Two paginated passes (one per economic category) minimum per sync.
    Runs every EVENT_SYNC_INTERVAL (default 6h).
    """
    days = min(days_ahead or settings.future_sync_days, 92)
    today = utcnow().date()
    date_to = today + timedelta(days=days)

    client = FinanceCalendarClient()
    try:
        raw_events = await client.fetch_calendar_range(today, date_to)
    except FinanceCalendarRateLimited as exc:
        log.warning("FinanceCalendar rate limited during future sync: %s", exc)
        return 0, 0
    except FinanceCalendarBudgetExhausted as exc:
        log.warning("FinanceCalendar budget guard refused future sync: %s", exc)
        return 0, 0
    except FinanceCalendarError as exc:
        log.error("FinanceCalendar future sync failed: %s", exc)
        return 0, 0

    rows = []
    skipped = 0
    for raw in raw_events:
        normalized = normalize_event(raw)
        if normalized is None:
            skipped += 1
            continue
        rows.append(normalized)

    inserted, updated, time_changed_ids = await upsert_events(session, rows)

    for event_id in time_changed_ids:
        await delete_pending_notifications_for_event(session, event_id)

    log.info(
        "future sync: fetched=%s normalized=%s skipped=%s +%s new ~%s updated %s rescheduled (window=%s..%s)",
        len(raw_events), len(rows), skipped, inserted, updated, len(time_changed_ids),
        today, date_to,
    )
    return inserted, updated


# ---------------------------------------------------------------- changes
async def refresh_recent_actuals(session: AsyncSession) -> int:
    """Process /changes since the last persisted cursor.

    Reads one page at a time (limit=500), advances the cursor only after
    each page is fully applied, stops when has_more == false.

    Cursor persistence:
      * has_more=False + no next_cursor + first poll → save `since` so the
        next poll continues from that timestamp (doesn't re-seed now-1h).
      * next_cursor present → save cursor AND since; next poll uses cursor.
      * 409 Conflict → the saved cursor is bound to a stale snapshot.
        Clear the state, seed a fresh `since`, retry once. If the retry
        also 409s, break — the next tick will start from clean state.

    Corrections to already-stored actuals are logged but not applied — the
    safety invariant says actuals only move from null to a value.
    """
    client = FinanceCalendarClient()
    state = await get_sync_state(session, CHANGES_CURSOR_KEY) or {}
    cursor = state.get("cursor")
    since = state.get("since")

    if not cursor and not since:
        seed = utcnow() - timedelta(hours=settings.initial_changes_lookback_hours)
        since = seed.strftime("%Y-%m-%dT%H:%M:%SZ")
        log.info("changes: first run — seeding since=%s", since)

    total_applied = 0
    total_corrections = 0
    pages = 0
    retried_stale = False

    while pages < 100:  # hard safety cap on pagination
        try:
            changes, next_cursor, has_more = await client.fetch_changes(
                cursor=cursor,
                since=since if not cursor else None,
            )
        except FinanceCalendarSnapshotStale as exc:
            if retried_stale:
                log.error(
                    "changes: stale cursor persisted after retry — giving up this cycle: %s",
                    exc,
                )
                break

            log.warning(
                "changes: cursor bound to stale snapshot (409) — resetting to "
                "since=now-%sh and retrying once: %s",
                settings.initial_changes_lookback_hours, exc,
            )
            # Clear the persisted state so even if the retry fails, the next
            # cycle starts clean instead of reloading the broken cursor.
            await set_sync_state(session, CHANGES_CURSOR_KEY, {})
            cursor = None
            seed = utcnow() - timedelta(hours=settings.initial_changes_lookback_hours)
            since = seed.strftime("%Y-%m-%dT%H:%M:%SZ")
            retried_stale = True
            continue

        except FinanceCalendarRateLimited as exc:
            log.warning("FinanceCalendar rate limited during changes sync: %s", exc)
            break
        except FinanceCalendarBudgetExhausted as exc:
            log.warning("FinanceCalendar budget guard refused changes sync: %s", exc)
            break
        except FinanceCalendarError as exc:
            log.error("FinanceCalendar changes sync failed: %s", exc)
            break

        # Successful fetch — a stale-cursor retry is now resolved.
        retried_stale = False

        applied, corrections = await _apply_changes(session, changes)
        total_applied += applied
        total_corrections += corrections

        # Advance cursor only AFTER this page applied successfully.
        if next_cursor:
            await set_sync_state(
                session, CHANGES_CURSOR_KEY,
                {"cursor": next_cursor, "since": since},
            )
            cursor = next_cursor
            since = None  # cursor takes over
        elif not has_more and since and not cursor:
            # First-ever poll returned nothing with has_more=False: no
            # cursor in the response, but we must save state so the next
            # 15-min tick doesn't re-seed "since=now-1h" forever.
            await set_sync_state(
                session, CHANGES_CURSOR_KEY,
                {"since": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")},
            )

        if not has_more:
            break
        pages += 1

    if total_applied or total_corrections:
        log.info(
            "changes: %s actuals applied, %s corrections skipped (pages=%s)",
            total_applied, total_corrections, pages + 1,
        )
    return total_applied


async def _apply_changes(session: AsyncSession, changes: list[dict]) -> tuple[int, int]:
    """Apply field-level change records. Returns (applied, corrections).

    Each change is {at, id, series_code, change, field, old, new}. We act
    ONLY on field == "actual". The new value is change["new"].
    """
    applied = 0
    corrections = 0

    for change in changes:
        if not isinstance(change, dict):
            continue

        if change.get("field") != "actual":
            continue

        event_external_id = change.get("id")
        if not event_external_id:
            continue

        new_actual = _stringify_actual(change.get("new"))
        if not new_actual:
            # "actual" was cleared (e.g. a "removed" change). Do not overwrite.
            continue

        event = await get_event_by_external_id(session, str(event_external_id))
        if event is None:
            # Event not in our DB — outside future-sync window. Ignore.
            continue

        if not event.actual:
            event.actual = new_actual
            applied += 1
        elif event.actual.strip() != new_actual.strip():
            # Source correction to an already-stored actual. Per safety
            # invariant: log and skip; do not silently overwrite.
            log.warning(
                "FinanceCalendar correction for %s: stored=%r new=%r — skipped, manual review needed",
                event_external_id, event.actual, new_actual,
            )
            corrections += 1

    if applied:
        await session.commit()
    return applied, corrections


def _stringify_actual(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return str(value)
    text = str(value).strip()
    return text[:64] if text and text.lower() not in {"none", "null"} else None