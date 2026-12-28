"""The current time. Everything that decides what is due asks here, so tests can move the clock."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

SETTLING_TIME = time(10)  # on Sundays


def now() -> datetime:
    return datetime.now(UTC)


def today(timezone: str) -> date:
    return now().astimezone(ZoneInfo(timezone)).date()


def last_settling_time(timezone: str) -> datetime:
    """Return the newest Sunday, 10:00 in a flat's own time zone, that has already come."""
    date_there = today(timezone)
    sunday = date_there - timedelta(days=date_there.isoweekday() % 7)
    settling_time = datetime.combine(sunday, SETTLING_TIME, ZoneInfo(timezone))
    return settling_time if settling_time <= now() else settling_time - timedelta(days=7)


def this_monday(timezone: str) -> date:
    """Return the Monday of the current week in a flat's own time zone."""
    monday = today(timezone)
    return monday - timedelta(days=monday.weekday())
