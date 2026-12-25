"""DEMO_TODAY: the one real-time source for the Python services, so a demo can run as if today were another date.

Set ``DEMO_TODAY=2027-01-05`` in the repository's .env (or the environment) and restart the services: ``now()`` is
then moved by whole days to that date, so the time of day stays real and the clock still advances. Unset (the
default) ``now()`` is exactly ``datetime.now(tz)``. Under pytest it is never moved: tests pass their own ``now``.
The web app has the same rule in web/src/lib/demo-clock.ts.
"""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta, tzinfo
from typing import Optional


def _demo_today() -> Optional[date]:
    raw = os.environ.get("DEMO_TODAY")
    if raw is None:  # the services load .env themselves; read just this name when nothing did yet
        try:
            import envfile
            raw = envfile._parse((envfile.ROOT / ".env").read_text(encoding="utf-8")).get("DEMO_TODAY")
        except Exception:  # noqa: BLE001  no .env: no override
            raw = None
    try:
        return date.fromisoformat(raw.strip()[:10]) if raw and raw.strip() else None
    except ValueError:
        return None


def offset_days() -> int:
    """Whole days from the real today to DEMO_TODAY; 0 when it is unset, not a date, or under pytest."""
    if "pytest" in sys.modules:
        return 0
    target = _demo_today()
    return (target - date.today()).days if target else 0


def now(tz: Optional[tzinfo] = None) -> datetime:
    """``datetime.now(tz)``, moved to DEMO_TODAY when it is set."""
    t = datetime.now(tz)
    days = offset_days()
    return t + timedelta(days=days) if days else t


def today() -> date:
    return now().date()
