from datetime import timedelta

from aiogram import F, Router
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import BTN, DIVIDER, IMPACT_EMOJI
from app.db.models import User
from app.db.repo import events_between
from app.services.renderer import currency_badge
from app.utils.timezones import fmt_time, to_local, utcnow

router = Router(name="calendar")


@router.message(F.text.in_({BTN.TODAY, BTN.TOMORROW, BTN.WEEK}))
async def show_calendar(message: Message, session: AsyncSession, user: User) -> None:
    tz_name = user.timezone
    now = utcnow()
    now_local = to_local(now, tz_name)
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)

    if message.text == BTN.TODAY:
        end_local = start_local + timedelta(days=1)
        title = f"📅 TODAY · {now_local.strftime('%A, %d %b %Y')}"
        single_day = True
    elif message.text == BTN.TOMORROW:
        start_local += timedelta(days=1)
        end_local = start_local + timedelta(days=1)
        title = f"📆 TOMORROW · {start_local.strftime('%A, %d %b %Y')}"
        single_day = True
    else:
        end_local = start_local + timedelta(days=7)
        end_date = start_local + timedelta(days=6)
        title = (
            f"🗓 WEEK · {start_local.strftime('%d %b')} – "
            f"{end_date.strftime('%d %b %Y')}"
        )
        single_day = False

    events = await events_between(session, start_local, end_local)
    events = [e for e in events if e.currency] or events

    if not events:
        await message.answer(f"{title}\n\nNo scheduled releases in this window.")
        return

    upcoming = sum(1 for e in events if e.event_time > now)
    released_no_result = sum(1 for e in events if not e.actual and e.event_time <= now)
    released_with_result = sum(1 for e in events if e.actual)
    high = sum(1 for e in events if e.impact == "high")
    medium = sum(1 for e in events if e.impact == "medium")
    low = sum(1 for e in events if e.impact == "low")

    lines = [
        title,
        "",
        f"📊 {len(events)} events · "
        f"⏳ {upcoming} upcoming · "
        f"✅ {released_no_result} released · "
        f"📊 {released_with_result} with results",
        f"🔴 {high} high · 🟠 {medium} medium · 🟢 {low} low",
        "",
        DIVIDER,
    ]

    # Group by day (multi-day views) then by currency (all views).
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
            for event in day_events:
                lines.append(_event_line(event, now, tz_name))

    lines += [
        "",
        DIVIDER,
        "🔴 High · 🟠 Medium · 🟢 Low",
        "⏳ Upcoming · ✅ Released · ✅📊 Result available",
    ]

    text = "\n".join(lines)
    for chunk in _chunks(text, 3800):
        await message.answer(chunk)


def _event_line(event, now, tz_name: str) -> str:
    emoji = IMPACT_EMOJI.get(event.impact, "⚪️")
    time_str = fmt_time(event.event_time, tz_name)
    name = event.event_name

    if event.actual:
        status = "✅📊"
    elif event.event_time <= now:
        status = "✅"
    else:
        status = "⏳"

    return f"{emoji} {time_str} · {name} · {status}"


def _chunks(text: str, size: int):
    """Split on blank lines first (between currency groups / days),
    then on single newlines if a group is unusually long."""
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