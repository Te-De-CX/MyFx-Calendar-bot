"""Finance Calendar API client for EconAlert.

Base URL: https://www.financecalendar.com/wp-json/fc/v1
Docs:     https://www.financecalendar.com/api/

Auth: X-API-Key header. Register at
https://www.financecalendar.com/account/ to obtain one, then set
FINANCECALENDAR_API_KEY in .env.

Attribution: rendered in the bot's Help screen (app/handlers/settings.py).
Do not remove.

Known provider limitations (verified against live API):

1. Some events have release_at_utc: null (all_day or month-precision).
   These are SKIPPED — the countdown system requires an exact UTC
   timestamp and must never substitute a date-only value.
2. consensus is not collected — forecast is always null.
3. The /changes feed returns field-level diffs, not event snapshots.
   Each record is {at, id, series_code, change, field, old, new}. Only
   field == "actual" records are acted on; the value lives in change["new"].
4. The /changes cursor is bound to its snapshot. When the server rotates
   snapshots, resuming from an old cursor returns 409 Conflict. Recovery
   in sync.py: discard cursor, re-seed since=now-1h, retry once.
"""

import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- exceptions
class FinanceCalendarError(RuntimeError):
    pass


class FinanceCalendarRateLimited(FinanceCalendarError):
    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class FinanceCalendarBudgetExhausted(FinanceCalendarError):
    """Our own daily budget guard tripped — do not call the API."""


class FinanceCalendarSnapshotStale(FinanceCalendarError):
    """The /changes cursor points at a superseded snapshot (HTTP 409)."""
    pass


@dataclass
class RateLimitSnapshot:
    limit: int | None = None
    remaining: int | None = None
    reset_at: str | None = None
    captured_at: float = field(default_factory=time.time)


# ---------------------------------------------------------------- mappings
COUNTRY_TO_CURRENCY: dict[str, str] = {
    "united states": "USD", "united states of america": "USD",
    "usa": "USD", "us": "USD",
    "united kingdom": "GBP", "uk": "GBP", "great britain": "GBP", "gb": "GBP",
    "eurozone": "EUR", "euro area": "EUR", "european union": "EUR", "eu": "EUR",
    # Eurozone member states — full names
    "germany": "EUR", "france": "EUR", "italy": "EUR", "spain": "EUR",
    "netherlands": "EUR", "ireland": "EUR", "portugal": "EUR", "belgium": "EUR",
    "austria": "EUR", "finland": "EUR", "greece": "EUR",
    # Eurozone member states — ISO 3166-1 alpha-2 codes (what the API
    # actually returns). Missing before this fix, so events with
    # country="DE", "FR", "IT", etc. fell through to NULL currency and
    # leaked past user filters. See _country_to_currency.
    "de": "EUR", "fr": "EUR", "it": "EUR", "es": "EUR", "nl": "EUR",
    "ie": "EUR", "pt": "EUR", "be": "EUR", "at": "EUR", "fi": "EUR", "gr": "EUR",
    "japan": "JPY", "jp": "JPY",
    "canada": "CAD", "ca": "CAD",
    "australia": "AUD", "au": "AUD",
    "new zealand": "NZD", "nz": "NZD",
    "switzerland": "CHF", "ch": "CHF",
    "china": "CNY", "cn": "CNY",
    "malaysia": "MYR", "my": "MYR",
    "south korea": "KRW", "korea": "KRW", "republic of korea": "KRW", "kr": "KRW",
    "india": "INR", "in": "INR",
    "hong kong": "HKD", "hong kong sar": "HKD", "hk": "HKD",
    "norway": "NOK", "no": "NOK",
    "sweden": "SEK", "se": "SEK",
}

IMPACT_MAP: dict[str, str] = {
    "high": "high", "medium": "medium", "med": "medium", "low": "low",
    "3": "high", "2": "medium", "1": "low",
}

ECONOMIC_CATEGORIES = ("economic-indicators", "central-banks-monetary-policy")
PAGE_SIZE = 500


# ---------------------------------------------------------------- client
class FinanceCalendarClient:
    """Thin client for Finance Calendar v1.

    Auth: X-API-Key header. The key is loaded from FINANCECALENDAR_API_KEY
    via Settings; if empty, requests will return 401.

    Budget:
      * Paid tier: 1000 req/day (per X-RateLimit-Limit).
      * Monthly cap exposed via X-RateLimit-Monthly-Limit header (not yet
        tracked locally — deferred until usage approaches it).
      * We cap normal operation at (daily_limit - reserved_requests).
      * On 429: FinanceCalendarRateLimited.
      * On 409: FinanceCalendarSnapshotStale — caller recovers.
    """

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float | None = None,
        api_key: str | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.financecalendar_base_url).rstrip("/")
        self.timeout = timeout if timeout is not None else settings.financecalendar_timeout
        self.api_key = api_key if api_key is not None else settings.financecalendar_api_key

        if not self.api_key:
            log.warning(
                "FINANCECALENDAR_API_KEY is not set — API will return 401. "
                "Register at https://www.financecalendar.com/account/ and add "
                "the key to .env."
            )

        self._reserved = settings.financecalendar_reserved_requests
        self._soft_limit = settings.financecalendar_soft_limit
        self._daily_count = 0
        self._daily_date: date = datetime.now(timezone.utc).date()

        self.last_rate_limit: RateLimitSnapshot | None = None

    # ------------------------------------------------------------ guard
    def _roll_daily_counter(self) -> None:
        today = datetime.now(timezone.utc).date()
        if today != self._daily_date:
            self._daily_date = today
            self._daily_count = 0

    def _budget_ok(self, *, critical: bool = False) -> None:
        self._roll_daily_counter()
        if self._daily_count >= self._soft_limit and not critical:
            raise FinanceCalendarBudgetExhausted(
                f"daily soft limit reached ({self._daily_count}/{self._soft_limit})"
            )
        snap = self.last_rate_limit
        if snap and snap.remaining is not None and snap.remaining <= self._reserved and not critical:
            raise FinanceCalendarBudgetExhausted(
                f"server reports only {snap.remaining} requests remaining"
            )

    def _record_call(self) -> None:
        self._roll_daily_counter()
        self._daily_count += 1

    def _record_headers(self, headers: httpx.Headers) -> None:
        self.last_rate_limit = RateLimitSnapshot(
            limit=_int_or_none(headers.get("X-RateLimit-Limit")),
            remaining=_int_or_none(headers.get("X-RateLimit-Remaining")),
            reset_at=headers.get("X-RateLimit-Reset"),
        )

    # ------------------------------------------------------------ http
    async def _get(self, path: str, params: dict, *, critical: bool = False) -> dict | list:
        self._budget_ok(critical=critical)
        url = f"{self.base_url}{path}"

        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["X-API-Key"] = self.api_key

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(url, params=params, headers=headers)

        self._record_call()
        self._record_headers(resp.headers)

        if resp.status_code == 401:
            raise FinanceCalendarError(
                f"401 from {path}: {resp.text[:200]} — check FINANCECALENDAR_API_KEY"
            )

        if resp.status_code == 402:
            raise FinanceCalendarError(
                f"402 from {path}: payment required — {resp.text[:200]}"
            )

        if resp.status_code == 429:
            retry_after = _int_or_none(resp.headers.get("Retry-After"))
            log.warning(
                "FinanceCalendar 429 on %s — remaining=%s reset=%s retry_after=%s",
                path,
                getattr(self.last_rate_limit, "remaining", None),
                getattr(self.last_rate_limit, "reset_at", None),
                retry_after,
            )
            raise FinanceCalendarRateLimited(f"429 from {path}", retry_after=retry_after)

        if resp.status_code == 409:
            log.warning(
                "FinanceCalendar 409 on %s — stale cursor/snapshot: %s",
                path, resp.text[:200],
            )
            raise FinanceCalendarSnapshotStale(
                f"409 from {path}: snapshot rotated mid-pagination — {resp.text[:200]}"
            )

        if resp.status_code >= 400:
            raise FinanceCalendarError(f"{resp.status_code} from {path}: {resp.text[:200]}")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise FinanceCalendarError(f"invalid JSON from {path}: {exc}") from exc

        log.info(
            "FinanceCalendar %s ok — remaining=%s limit=%s reset=%s",
            path,
            getattr(self.last_rate_limit, "remaining", None),
            getattr(self.last_rate_limit, "limit", None),
            getattr(self.last_rate_limit, "reset_at", None),
        )
        return payload

    # ------------------------------------------------------------ endpoints
    async def fetch_calendar_range(self, date_from: date, date_to: date) -> list[dict]:
        all_events: list[dict] = []
        for category in ECONOMIC_CATEGORIES:
            page_events = await self._fetch_category(date_from, date_to, category)
            all_events.extend(page_events)
        return all_events

    async def _fetch_category(
        self, date_from: date, date_to: date, category: str
    ) -> list[dict]:
        events: list[dict] = []
        offset = 0
        while True:
            params = {
                "from": date_from.isoformat(),
                "to": date_to.isoformat(),
                "category": category,
                "limit": PAGE_SIZE,
                "offset": offset,
            }
            payload = await self._get("/calendar", params)
            page = _extract_events(payload)
            events.extend(page)

            total: int | None = None
            if isinstance(payload, dict):
                total = _int_or_none(payload.get("total"))

            if len(page) < PAGE_SIZE:
                break
            offset += PAGE_SIZE
            if total is not None and offset >= total:
                break

        log.info(
            "FinanceCalendar /calendar category=%s window=%s..%s events=%s",
            category, date_from, date_to, len(events),
        )
        return events

    async def fetch_changes(
        self,
        cursor: str | None = None,
        since: str | None = None,
    ) -> tuple[list[dict], str | None, bool]:
        params: dict = {"limit": PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        elif since:
            params["since"] = since
        else:
            raise FinanceCalendarError("fetch_changes requires either cursor or since")

        payload = await self._get("/changes", params)
        if not isinstance(payload, dict):
            return [], None, False

        changes = payload.get("changes")
        if not isinstance(changes, list):
            changes = []

        next_cursor = payload.get("next_cursor")
        if not isinstance(next_cursor, str) or not next_cursor:
            next_cursor = None

        has_more = bool(payload.get("has_more"))

        return changes, next_cursor, has_more

    # ------------------------------------------------------------ introspection
    @property
    def daily_count(self) -> int:
        self._roll_daily_counter()
        return self._daily_count

    @property
    def daily_soft_limit(self) -> int:
        return self._soft_limit


# ---------------------------------------------------------------- normalizer
def normalize_event(raw: dict) -> dict | None:
    ext_id = raw.get("id")
    if not ext_id:
        return None

    category = raw.get("category")
    if category is not None and category not in ECONOMIC_CATEGORIES:
        return None

    release_raw = raw.get("release_at_utc")
    if not release_raw:
        return None

    try:
        event_time = datetime.fromisoformat(str(release_raw).replace("Z", "+00:00"))
    except ValueError:
        log.warning("FinanceCalendar event %s has unparseable release_at_utc %r — skipped",
                    ext_id, release_raw)
        return None

    if event_time.tzinfo is None:
        log.warning("FinanceCalendar event %s has naive timestamp %r — skipped",
                    ext_id, release_raw)
        return None

    title = str(raw.get("name") or raw.get("title") or "").strip()
    if not title:
        return None

    country = _clean(raw.get("country"))
    currency = _country_to_currency(country)
    impact = _normalize_impact(raw.get("impact"), str(ext_id))

    return {
        "external_id": str(ext_id),
        "country": country[:64] if country else None,
        "currency": currency,
        "event_name": title[:256],
        "impact": impact,
        "event_time": event_time.astimezone(timezone.utc),
        "forecast": _stringify(raw.get("consensus")),
        "previous": _stringify(raw.get("prior")),
        "actual": _stringify(raw.get("actual")),
        "unit": _clean(raw.get("unit")),
        "source": "financecalendar",
        "symbol": None,
    }


# ---------------------------------------------------------------- helpers
def _extract_events(payload) -> list[dict]:
    if isinstance(payload, list):
        return [p for p in payload if isinstance(p, dict)]
    if isinstance(payload, dict):
        for key in ("events", "data", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return [p for p in value if isinstance(p, dict)]
    return []


def _country_to_currency(country: str | None) -> str | None:
    if not country:
        return None
    return COUNTRY_TO_CURRENCY.get(country.strip().lower())


def _normalize_impact(value, event_id: str) -> str:
    if value is None:
        log.warning("FinanceCalendar event %s has no impact — defaulting to low", event_id)
        return "low"
    text = str(value).strip().lower()
    mapped = IMPACT_MAP.get(text)
    if mapped:
        return mapped
    log.warning("FinanceCalendar event %s has unknown impact %r — defaulting to low",
                event_id, value)
    return "low"


def _clean(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"none", "n/a", "null"}:
        return None
    return text


def _stringify(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return str(value)
    text = str(value).strip()
    return text[:64] if text and text.lower() not in {"none", "null"} else None


def _int_or_none(value) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None