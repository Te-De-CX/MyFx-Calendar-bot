from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def resolve_tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return ZoneInfo("UTC")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_local(dt: datetime, tz_name: str | None) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(resolve_tz(tz_name))


def fmt_time(dt: datetime, tz_name: str | None, fmt: str = "%H:%M") -> str:
    return to_local(dt, tz_name).strftime(fmt)


def fmt_day(dt: datetime, tz_name: str | None) -> str:
    return to_local(dt, tz_name).strftime("%a %d %b")