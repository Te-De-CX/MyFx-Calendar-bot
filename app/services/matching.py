from dataclasses import dataclass

from app.constants import (
    ALERT_TIMINGS,
    INSTRUMENT_MAP,
    INSTRUMENT_PRIORITY,
    TRADING_SESSIONS,
    TRADING_SESSIONS_BY_KEY,
)
from app.db.models import Destination, EconomicEvent, UserPreference


@dataclass(frozen=True)
class ResolvedConfig:
    impacts: frozenset[str]
    filter_type: str
    currencies: frozenset[str]
    instruments: frozenset[str]
    timings: frozenset[str]
    sessions: frozenset[str]
    timezone: str


def resolve(destination: Destination, prefs: UserPreference, tz: str) -> ResolvedConfig:
    settings = destination.settings or {}
    inherit = settings.get("inherit", destination.destination_type == "personal")

    if inherit:
        impacts = {
            key for key, col in (
                ("high", "high_impact"), ("medium", "medium_impact"), ("low", "low_impact"),
            ) if getattr(prefs, col)
        }
        return ResolvedConfig(
            impacts=frozenset(impacts),
            filter_type=prefs.filter_type,
            currencies=frozenset(prefs.currencies or []),
            instruments=frozenset(prefs.instruments or []),
            timings=frozenset(prefs.enabled_timings),
            sessions=frozenset(prefs.enabled_sessions),
            timezone=tz,
        )

    impacts = set(settings.get("impacts") or [])
    timings = set(settings.get("timings") or [])
    sessions = set(settings.get("sessions") or [])
    filter_type = settings.get("filter_type", prefs.filter_type)

    return ResolvedConfig(
        impacts=frozenset(impacts or {
            k for k, c in (("high", "high_impact"), ("medium", "medium_impact"), ("low", "low_impact"))
            if getattr(prefs, c)
        }),
        filter_type=filter_type,
        currencies=frozenset(settings.get("currencies") or (prefs.currencies or [])),
        instruments=frozenset(settings.get("instruments") or (prefs.instruments or [])),
        timings=frozenset(timings or prefs.enabled_timings),
        sessions=frozenset(sessions or prefs.enabled_sessions),
        timezone=settings.get("timezone", tz),
    )


def event_matches(event: EconomicEvent, config: ResolvedConfig) -> bool:
    if event.impact not in config.impacts:
        return False

    if not event.currency:
        return True

    if config.filter_type == "instrument":
        if not config.instruments:
            return True
        return any(
            event.currency in INSTRUMENT_MAP.get(inst, set()) for inst in config.instruments
        )

    if not config.currencies:
        return True
    if "__all__" in config.currencies:
        return True
    return event.currency in config.currencies


def relevant_instruments(event: EconomicEvent, config: ResolvedConfig) -> list[str]:
    """Instruments to show in the 🎯 relevance line.

    When the user filters by instrument, we show exactly what they follow.
    When they filter by currency, we rank by INSTRUMENT_PRIORITY so gold
    (XAUUSD) and the major FX pairs appear before tail instruments, then
    cap at 6 to keep the alert readable on mobile.
    """
    if config.filter_type == "instrument" and config.instruments:
        return sorted(
            inst for inst in config.instruments
            if event.currency in INSTRUMENT_MAP.get(inst, set())
        )

    matches = [
        inst for inst in INSTRUMENT_PRIORITY
        if event.currency in INSTRUMENT_MAP.get(inst, set())
    ]
    return matches[:6]


def enabled_timing_offsets(config: ResolvedConfig) -> list[tuple[str, int]]:
    return [
        (t.key, t.minutes) for t in ALERT_TIMINGS if t.key in config.timings
    ]


def session_defs(config: ResolvedConfig):
    return [TRADING_SESSIONS_BY_KEY[k] for k in config.sessions if k in TRADING_SESSIONS_BY_KEY]