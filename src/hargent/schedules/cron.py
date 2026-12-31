"""Cron expressions of schedules: checking them, their next times in a time zone, and saying them in words."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter

from hargent.domain.errors import HargentError

DAYS = ["Sundays", "Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays"]
CHECKED_TIMES = 50  # times looked at to find the shortest gap of a cron


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise HargentError(f"Unknown time zone '{name}'", code="invalid_timezone") from None


def check(cron: str, timezone: str, min_interval_s: float) -> None:
    """A standard 5-field cron, in a known time zone, firing at most once every `min_interval_s`."""
    zone(timezone)
    if len(cron.split()) != 5 or not croniter.is_valid(cron):
        raise HargentError(
            f"'{cron}' is not a cron expression (5 fields: minute hour day month weekday)",
            code="invalid_cron",
        )
    times = next_times(cron, timezone, datetime.now(UTC), CHECKED_TIMES)
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:], strict=False)]
    if gaps and min(gaps) < min_interval_s:
        raise HargentError(
            f"This schedule runs more often than once every {_duration(min_interval_s)}",
            code="schedule_too_frequent",
        )


def next_times(cron: str, timezone: str, after: datetime, count: int = 1) -> list[datetime]:
    """The next `count` times after `after`, in UTC, computed in `timezone` (daylight saving included)."""
    it = croniter(cron, after.astimezone(zone(timezone)))
    return [it.get_next(datetime).astimezone(UTC) for _ in range(count)]


def next_time(cron: str, timezone: str, after: datetime) -> datetime:
    return next_times(cron, timezone, after)[0]


def describe(cron: str) -> str:
    """The cron in words for the usual cases ("Weekdays at 08:00"), else the expression itself."""
    fields = cron.split()
    if len(fields) != 5:
        return cron
    minute, hour, day, month, weekday = fields
    if minute.startswith("*/") and minute[2:].isdigit() and hour == day == month == weekday == "*":
        return f"Every {int(minute[2:])} minutes"
    if not minute.isdigit() or day != "*" or month != "*":
        return f"Cron {cron}"
    if hour == "*" and weekday == "*":
        return "Every hour" if minute == "0" else f"Every hour at :{int(minute):02d}"
    if not hour.isdigit():
        return f"Cron {cron}"
    at = f"{int(hour):02d}:{int(minute):02d}"
    if weekday == "*":
        return f"Every day at {at}"
    if weekday in ("1-5", "MON-FRI", "mon-fri"):
        return f"Weekdays at {at}"
    if weekday.isdigit() and int(weekday) <= 7:
        return f"{DAYS[int(weekday) % 7]} at {at}"
    return f"Cron {cron}"


def _duration(seconds: float) -> str:
    if seconds % 3600 == 0:
        hours = int(seconds // 3600)
        return f"{hours} hour{'s' if hours > 1 else ''}"
    if seconds % 60 == 0:
        minutes = int(seconds // 60)
        return f"{minutes} minute{'s' if minutes > 1 else ''}"
    return f"{seconds:g} seconds"
