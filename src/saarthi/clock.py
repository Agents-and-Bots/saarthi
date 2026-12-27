"""The current time. Everything that decides what is due asks here, so tests can move the clock."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo


def now() -> datetime:
    return datetime.now(UTC)


def this_monday(timezone: str) -> date:
    """Return the Monday of the current week in a flat's own time zone."""
    today = now().astimezone(ZoneInfo(timezone)).date()
    return today - timedelta(days=today.weekday())
