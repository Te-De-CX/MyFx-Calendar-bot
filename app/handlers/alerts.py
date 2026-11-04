"""Handler for the 🔔 My Alerts dashboard button."""

import logging
from datetime import timedelta

from aiogram import F, Router
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import BTN, DIVIDER, IMPACT_EMOJI
from app.db.models import User
from app.db.repo import destinations_for_owner, events_between
from app.services import matching
from app.utils.timezones import fmt_day, fmt_time, utcnow

log = logging.getLogger(__name__)
router = Router(name="alerts")


@router.message(F.text == BTN.ALERTS)
async def my_alerts(message: Message, session: AsyncSession, user: User) -> None:
    tz = user.timezone
    prefs = user.preferences

    destinations = await destinations_for_owner(session, user.id)
    personal = next(
        (d for d in destinations if d.destination_type == "personal" and d.is_active),
        None,
    )
    if personal is None:
        await message.answer(
            "🔔 <b>MY ALERTS</b>\n\n"
            "No active personal destination found.\n"
            "Re-run /start to reset your setup."
        )
        return

    config = matching.resolve(personal, prefs, tz)
    offsets = matching.enabled_timing_offsets(config)
    if not offsets:
        await message.answer(
            "🔔 <b>MY ALERTS</b>\n\n"
            "No alert timings are enabled yet.\n\n"
            "Open <b>📊 Preferences</b> to enable 1h, 30m, 15m, 5m or release alerts."
        )
        return

    now = utcnow()
    window_end = now + timedelta(hours=48)
    events = await events_between(session, now, window_end)
    matching_events = [e for e in events if matching.event_matches(e, config)]

    impacts = ", ".join(sorted(config.impacts)) or "—"
    from app.constants import ALERT_TIMINGS

    timing_order = {t.key: i for i, t in enumerate(ALERT_TIMINGS)}
    timings_by_key = {t.key: t for t in ALERT_TIMINGS}
    timings = ", ".join(
        timings_by_key[k].label
        for k, _ in sorted(offsets, key=lambda x: timing_order.get(x[0], 99))
    ) or "—"

    if config.filter_type == "instrument":
        following = ", ".join(sorted(config.instruments)) or "—"
        mode_label = "Instruments"
    else:
        following = ", ".join(
            sorted(c for c in config.currencies if c != "__all__")
        ) or ("All currencies" if "__all__" in config.currencies else "—")
        mode_label = "Currencies"

    lines = [
        "🔔 <b>MY ALERTS</b>",
        "",
        "Here's how your alerts are configured.",
        "",
        DIVIDER,
        "",
        f"🎯 <b>Impact</b>  ·  {impacts}",
        f"🌐 <b>{mode_label}</b>  ·  {following}",
        f"⏰ <b>Timings</b>  ·  {timings}",
        f"🌍 <b>Timezone</b>  ·  {tz}",
    ]

    if not matching_events:
        lines += ["", DIVIDER, "", "No matching events in the next 48 hours."]
    else:
        shown = matching_events[:5]
        lines += [
            "",
            DIVIDER,
            "",
            f"📅 <b>Next {len(shown)} of {len(matching_events)} matching events</b>",
        ]
        for event in shown:
            clock = fmt_time(event.event_time, tz)
            day = fmt_day(event.event_time, tz)
            emoji = IMPACT_EMOJI.get(event.impact, "⚪️")
            cur = event.currency or "—"
            lines.append("")
            lines.append(f"{emoji} <b>{clock}</b> · {day} · {cur}")
            lines.append(f"   {event.event_name}")

            fire_times = []
            for key, minutes in offsets:
                fire_at = event.event_time - timedelta(minutes=minutes)
                if fire_at > now:
                    fire_times.append(fmt_time(fire_at, tz))
            if fire_times:
                lines.append(f"   🔔 <i>alerts at {', '.join(fire_times)}</i>")

    lines += ["", DIVIDER, "", "<i>Change your alert settings in 📊 Preferences.</i>"]

    text = "\n".join(lines)
    for chunk in _chunks(text, 3800):
        await message.answer(chunk)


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