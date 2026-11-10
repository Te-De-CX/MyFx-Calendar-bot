from app.constants import (
    CURRENCY_LABEL,
    DISCLAIMER,
    IMPACT_EMOJI,
    IMPACT_LABEL,
    SESSION_DESCRIPTIONS,
    SESSION_PRE_ALERT_MINUTES,
)
from app.db.models import EconomicEvent
from app.utils.timezones import fmt_day, fmt_time

IMPACT_TAG_LABEL = {
    "high": "HIGH",
    "medium": "MED",
    "low": "LOW",
}


def currency_badge(code: str | None) -> str:
    if not code:
        return "🌐"
    return CURRENCY_LABEL.get(code, code)


def event_line(event: EconomicEvent, tz: str) -> str:
    return (
        f"{IMPACT_EMOJI.get(event.impact, '⚪️')} "
        f"<b>{fmt_time(event.event_time, tz)}</b> · {event.event_name}"
    )


# ---------------------------------------------------------------- countdown
def render_alert(event: EconomicEvent, timing_key: str, relevance: list[str], tz: str) -> str:
    if timing_key == "release":
        return render_release(event, relevance, tz)

    from app.constants import ALERT_TIMINGS_BY_KEY

    minutes = ALERT_TIMINGS_BY_KEY[timing_key].minutes
    label = "1 Hour Warning" if minutes == 60 else f"{minutes} Minute Warning"

    return "\n".join(_compose_event_alert(
        header=f"⏰ <b>{label}</b>",
        event=event,
        actual_line=None,
        relevance=relevance,
    ))


# ---------------------------------------------------------------- release now
def render_release(event: EconomicEvent, relevance: list[str], tz: str) -> str:
    """Fires at release_time regardless of whether the actual is available."""
    actual_line = (
        f"✅ Actual: <b>{event.actual}</b>"
        if event.has_actual
        else "⏳ Actual: <i>Pending</i>"
    )
    return "\n".join(_compose_event_alert(
        header="🚨 <b>Release Now</b>",
        event=event,
        actual_line=actual_line,
        relevance=relevance,
        include_surprise=True,
    ))


# ---------------------------------------------------------------- result
def render_result(event: EconomicEvent, relevance: list[str], tz: str) -> str:
    """Follow-up notification sent when the actual value becomes available."""
    actual_line = f"✅ Actual: <b>{event.actual}</b>" if event.actual else None
    return "\n".join(_compose_event_alert(
        header="📢 <b>Result</b>",
        event=event,
        actual_line=actual_line,
        relevance=relevance,
        include_surprise=True,
        include_disclaimer=True,
    ))


# ---------------------------------------------------------------- grouped
def render_grouped_alert(
    events: list[EconomicEvent], timing_key: str, relevance: list[str], tz: str
) -> str:
    from app.constants import ALERT_TIMINGS_BY_KEY
    minutes = ALERT_TIMINGS_BY_KEY[timing_key].minutes
    label = "1 Hour Warning" if minutes == 60 else f"{minutes} Minute Warning"
    return _compose_grouped(
        header=f"⏰ <b>{label}</b>",
        events=events,
        tz=tz,
        relevance=relevance,
    )


def render_grouped_release(
    events: list[EconomicEvent], relevance: list[str], tz: str
) -> str:
    return _compose_grouped(
        header="🚨 <b>Release Now</b>",
        events=events,
        tz=tz,
        relevance=relevance,
        include_actuals=True,
    )


def render_grouped_result(
    events: list[EconomicEvent], relevance: list[str], tz: str
) -> str:
    return _compose_grouped(
        header="📢 <b>Result</b>",
        events=events,
        tz=tz,
        relevance=relevance,
        include_actuals=True,
        include_disclaimer=True,
    )


def _compose_grouped(
    header: str,
    events: list[EconomicEvent],
    tz: str,
    relevance: list[str],
    include_actuals: bool = False,
    include_disclaimer: bool = False,
) -> str:
    """Template A: header, N-events line, impact-tagged bullets, relevance."""
    release_time = fmt_time(events[0].event_time, tz)
    lines = [
        header,
        "",
        f"<b>{len(events)} events at {release_time}</b>",
        "",
    ]
    for event in events:
        emoji = IMPACT_EMOJI.get(event.impact, "⚪️")
        tag = _impact_tag(event.impact)
        bullet = f"{emoji}{tag} {event.event_name}"
        if include_actuals and event.has_actual:
            bullet += f" — <b>{event.actual}</b>"
        lines.append(bullet)

    if relevance:
        lines += ["", f"🎯 {' · '.join(relevance)}"]

    if include_disclaimer:
        lines += ["", DISCLAIMER]

    return "\n".join(lines)


def _impact_tag(impact: str) -> str:
    label = IMPACT_TAG_LABEL.get(impact)
    if not label:
        return ""
    return f" [<b>{label}</b>]"


# ---------------------------------------------------------------- session
def render_session(session, opens_at, tz: str, *, pre: bool) -> str:
    """Session alerts show UTC — universal reference, no personal tz leaked
    into group or channel messages where users are in different timezones."""
    utc_time = fmt_time(opens_at, "UTC")
    description = SESSION_DESCRIPTIONS.get(getattr(session, "key", ""), "")

    if pre:
        title = f"🕐 <b>{session.label.upper()} SESSION</b>"
        body = (
            f"The <b>{session.label}</b> trading session opens in "
            f"<b>{SESSION_PRE_ALERT_MINUTES} minutes</b>."
        )
    else:
        title = f"🔔 <b>{session.label.upper()} SESSION — OPEN</b>"
        body = f"The <b>{session.label}</b> trading session is now live."

    lines = [title, "", body, "", f"🕐 <b>{utc_time} UTC</b>"]
    if description:
        lines += ["", f"🌍 <i>{description}</i>"]
    return "\n".join(lines)


# ---------------------------------------------------------------- helpers
def _compose_event_alert(
    header: str,
    event: EconomicEvent,
    actual_line: str | None,
    relevance: list[str],
    include_surprise: bool = False,
    include_disclaimer: bool = False,
) -> list[str]:
    prefix = f"{event.currency} " if event.currency else ""
    impact_paren = _impact_paren(event.impact)
    event_line_str = f"<b>{prefix}{event.event_name}</b>"
    if impact_paren:
        event_line_str += f" ({impact_paren})"

    lines = [header, "", event_line_str]

    if actual_line:
        lines.append(actual_line)

    facts = _facts_line(event.forecast, event.previous)
    if facts:
        lines.append(facts)

    if include_surprise:
        surprise = _surprise(event.actual, event.forecast)
        if surprise:
            lines += ["", f"🔥 Surprise: <b>{surprise}</b>"]

    if relevance:
        lines += ["", f"🎯 {' · '.join(relevance)}"]

    if include_disclaimer:
        lines += ["", DISCLAIMER]

    return lines


def _impact_paren(impact: str) -> str:
    return {
        "high": "High impact",
        "medium": "Medium impact",
        "low": "Low impact",
    }.get(impact, "")


def _facts_line(forecast: str | None, previous: str | None) -> str:
    parts = []
    if forecast:
        parts.append(f"Forecast: <b>{forecast}</b>")
    if previous:
        parts.append(f"Previous: <b>{previous}</b>")
    return " | ".join(parts)


def _surprise(actual: str | None, forecast: str | None) -> str | None:
    if not actual or not forecast:
        return None
    try:
        diff = float(actual.replace("%", "").replace(",", "")) - float(
            forecast.replace("%", "").replace(",", "")
        )
    except ValueError:
        return None
    sign = "+" if diff > 0 else ""
    return f"{sign}{round(diff, 3)}"