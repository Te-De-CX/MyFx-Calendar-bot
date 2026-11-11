from datetime import datetime, timedelta

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import BTN, DIVIDER, IMPACT_EMOJI
from app.db.models import User
from app.db.repo import events_between
from app.services.renderer import currency_badge
from app.utils.timezones import fmt_time, to_local, utcnow

router = Router(name="calendar")

IMPACT_TAG_LABEL = {
    "high": "HIGH",
    "medium": "MED",
    "low": "LOW",
}


def _impact_tag(impact: str) -> str:
    label = IMPACT_TAG_LABEL.get(impact)
    if not label:
        return ""
    return f" [<b>{label}</b>]"


def _build_calendar_text(
    events: list,
    tz_name: str,
    header: str,
    now: datetime,
    *,
    show_countdown: bool,
    single_day: bool,
    refresh_hint: str | None = None,
) -> str | None:
    """Render the calendar view for a given events list.

    Returns None when there are no events to render, so callers can send
    a contextual empty message.
    """
    events = [e for e in events if e.currency] or events
    if not events:
        return None

    upcoming = sum(1 for e in events if not e.actual and e.event_time > now)
    released_no_result = sum(1 for e in events if not e.actual and e.event_time <= now)
    released_with_result = sum(1 for e in events if e.actual)
    high = sum(1 for e in events if e.impact == "high")
    medium = sum(1 for e in events if e.impact == "medium")
    low = sum(1 for e in events if e.impact == "low")

    lines = [
        header,
        "",
        f"📊 {len(events)} events · "
        f"⏳ {upcoming} upcoming · "
        f"✅ {released_no_result} released · "
        f"📊 {released_with_result} with results",
        f"🔴 {high} high · 🟠 {medium} medium · 🟢 {low} low",
        "",
        DIVIDER,
    ]

    grouped: dict[str, dict[str, list]] = {}
    for event in events:
        if single_day:
            day_key = ""
        else:
            day_key = to_local(event.event_time, tz_name).strftime("%A · %d %b %Y")
        currency_key = event.currency or "🌐"
        grouped.setdefault(day_key, {}).setdefault(currency_key, []).append(event)

    for day_key, currencies in grouped.items():
        if day_key:
            lines += ["", f"📅 <b>{day_key}</b>"]
        for currency, day_events in currencies.items():
            lines += ["", f"<b>{currency_badge(currency)}</b>"]
            prev_was_upcoming = False
            for i, event in enumerate(day_events):
                is_upcoming = not event.actual and event.event_time > now
                show_cd = show_countdown and is_upcoming
                if i > 0 and (show_cd or prev_was_upcoming):
                    lines.append("")
                lines.extend(_format_event_block(event, now, tz_name, show_cd))
                prev_was_upcoming = show_cd

    lines += [
        "",
        DIVIDER,
        "🔴 High · 🟠 Medium · 🟢 Low",
        "⏳ Upcoming · ✅ Released · ✅📊 Result available",
    ]

    if show_countdown and upcoming > 0 and refresh_hint:
        as_of_local = fmt_time(now, tz_name)
        lines.append(f"🔄 Countdowns as of {as_of_local} — tap {refresh_hint} to refresh")

    return "\n".join(lines)


@router.message(F.text.in_({BTN.TODAY, BTN.TOMORROW, BTN.WEEK}))
async def show_calendar(message: Message, session: AsyncSession, user: User) -> None:
    tz_name = user.timezone
    now = utcnow()
    now_local = to_local(now, tz_name)
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)

    is_week_view = message.text == BTN.WEEK
    show_countdown = not is_week_view

    if message.text == BTN.TODAY:
        end_local = start_local + timedelta(days=1)
        header = f"📅 TODAY · {now_local.strftime('%A, %d %b %Y')}"
        single_day = True
        refresh_button = BTN.TODAY
    elif message.text == BTN.TOMORROW:
        start_local += timedelta(days=1)
        end_local = start_local + timedelta(days=1)
        header = f"📆 TOMORROW · {start_local.strftime('%A, %d %b %Y')}"
        single_day = True
        refresh_button = BTN.TOMORROW
    else:
        end_local = start_local + timedelta(days=7)
        end_date = start_local + timedelta(days=6)
        header = (
            f"🗓 WEEK · {start_local.strftime('%d %b')} – "
            f"{end_date.strftime('%d %b %Y')}"
        )
        single_day = False
        refresh_button = BTN.WEEK

    events = await events_between(session, start_local, end_local)
    text = _build_calendar_text(
        events, tz_name, header, now,
        show_countdown=show_countdown,
        single_day=single_day,
        refresh_hint=refresh_button,
    )

    if text is None:
        await message.answer(f"{header}\n\nNo scheduled releases in this window.")
        return

    for chunk in _chunks(text, 3800):
        await message.answer(chunk)


@router.callback_query(F.data == "sum:view:daily")
async def view_daily_summary_calendar(
    call: CallbackQuery, session: AsyncSession, user: User
) -> None:
    """Rendered when the user taps 'View all N events' on a daily summary.

    Sends a NEW message (does not edit) so the summary stays in history.
    Shows the full Today view including events outside the user's filters
    — the summary itself is filtered, but 'view all' opens the unfiltered
    calendar for context.
    """
    await call.answer()
    tz_name = user.timezone
    now = utcnow()
    now_local = to_local(now, tz_name)
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)

    events = await events_between(session, start_local, end_local)
    header = f"📅 TODAY · {now_local.strftime('%A, %d %b %Y')}"
    text = _build_calendar_text(
        events, tz_name, header, now,
        show_countdown=True,
        single_day=True,
        refresh_hint=BTN.TODAY,
    )
    if text is None:
        await call.message.answer(f"{header}\n\nNo scheduled releases today.")
        return

    for chunk in _chunks(text, 3800):
        await call.message.answer(chunk)


@router.callback_query(F.data == "sum:view:weekly")
async def view_weekly_summary_calendar(
    call: CallbackQuery, session: AsyncSession, user: User
) -> None:
    """Rendered when the user taps 'View full week' on a weekly summary.

    Sends a NEW message. Shows Monday through Sunday of the current week
    (matches the weekly summary's range, decision 4).
    """
    await call.answer()
    tz_name = user.timezone
    now = utcnow()
    now_local = to_local(now, tz_name)

    monday = (now_local - timedelta(days=now_local.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    next_monday = monday + timedelta(days=7)
    sunday_end = monday + timedelta(days=6)

    events = await events_between(session, monday, next_monday)
    header = (
        f"🗓 WEEK · {monday.strftime('%d %b')} – "
        f"{sunday_end.strftime('%d %b %Y')}"
    )
    text = _build_calendar_text(
        events, tz_name, header, now,
        show_countdown=False,
        single_day=False,
        refresh_hint=None,
    )
    if text is None:
        await call.message.answer(f"{header}\n\nNo scheduled releases this week.")
        return

    for chunk in _chunks(text, 3800):
        await call.message.answer(chunk)


def _format_event_block(
    event, now, tz_name: str, show_countdown: bool
) -> list[str]:
    emoji = IMPACT_EMOJI.get(event.impact, "⚪️")
    tag = _impact_tag(event.impact)
    time_str = fmt_time(event.event_time, tz_name)
    name = event.event_name
    header = f"{emoji}{tag} {time_str} · {name}"

    if event.actual:
        return [f"{header} · ✅📊"]
    if event.event_time <= now:
        return [f"{header} · ✅"]

    if show_countdown:
        countdown = _format_countdown(event.event_time - now)
        return [
            header,
            f"   ⏳ {countdown} until release",
        ]
    return [f"{header} · ⏳"]


def _format_countdown(delta: timedelta) -> str:
    total_seconds = int(delta.total_seconds())
    if total_seconds < 60:
        return "<1m"
    total_minutes = total_seconds // 60
    if total_minutes < 60:
        return f"{total_minutes}m"
    hours, minutes = divmod(total_minutes, 60)
    return f"{hours}h {minutes}m"


def _chunks(text: str, size: int):
    while len(text) > size:
        cut = text.rfind("\n\n", 0, size)
        if cut == -1:
            cut = text.rfind("\n", 0, size)
        if cut == -1:
            cut = size
        yield text[:cut].rstrip()
        text = text[cut:].lstrip("\n")
    if text.strip():
        yield text