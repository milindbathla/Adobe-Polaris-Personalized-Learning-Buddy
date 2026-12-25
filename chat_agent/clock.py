"""The one place this package reads real time (CLAUDE.md 5: never call datetime.now() elsewhere). Everything else
takes a ``clock`` callable, so tests and simulations control time."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable

IST = timezone(timedelta(hours=5, minutes=30))  # the KB, the seeds and the calendar use +05:30

Clock = Callable[[], datetime]


def system_clock() -> datetime:
    import demo_clock  # DEMO_TODAY: the demo's date
    return demo_clock.now(IST)


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")
