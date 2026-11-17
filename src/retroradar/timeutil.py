"""Time helpers. Everything is stored in UTC; Europe/Bucharest is used only for scheduling and display.

zoneinfo handles daylight-saving transitions, so "08:00 local" stays 08:00 across the March/October changes.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Europe/Bucharest")


def utcnow() -> datetime:
    return datetime.now(UTC)


def ensure_utc(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; we always write UTC, so naive means UTC."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def to_local(dt: datetime) -> datetime:
    return ensure_utc(dt).astimezone(LOCAL_TZ)


def local_date(dt: datetime | None = None) -> date:
    return to_local(dt or utcnow()).date()


def format_local(dt: datetime | None, fmt: str = "%d %b %H:%M") -> str:
    return to_local(dt).strftime(fmt) if dt else "never"


def humanize_age(dt: datetime | None, now: datetime | None = None) -> str:
    if dt is None:
        return "never"
    seconds = int(((now or utcnow()) - ensure_utc(dt)).total_seconds())
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} d ago"
