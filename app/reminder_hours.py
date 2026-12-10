"""Sending window for reminders without a fixed clock time."""

from datetime import datetime
from zoneinfo import ZoneInfo

MOSCOW = ZoneInfo("Europe/Moscow")


def within_reminder_hours() -> bool:
    """Allow delivery from 09:00 inclusive until 21:00 Moscow time."""
    return 9 <= datetime.now(MOSCOW).hour < 21
