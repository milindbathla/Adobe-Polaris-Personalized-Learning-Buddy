"""The Calendar Object's clock (CLAUDE.md 5: time comes from the injected clock, never datetime.now()).

The calendar stamped valid_from / last_updated with wall-clock time, so a simulated 27 Jul 2026 block carried
2026-11-28 22:50 UTC (REVIEW U7). Callers that own a clock (the agent gateway binds the orchestrator's) register it
here; without one this is real UTC time.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional

_provider: Optional[Callable[[], datetime]] = None


def set_clock(fn: Optional[Callable[[], datetime]]) -> None:
    global _provider
    _provider = fn


def now() -> datetime:
    import demo_clock  # DEMO_TODAY: the demo's date
    t = _provider() if _provider is not None else demo_clock.now(timezone.utc)
    return t if t.tzinfo is not None else t.replace(tzinfo=timezone.utc)
