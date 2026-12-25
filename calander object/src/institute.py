"""Institute-wide data for the Calendar Object, read from the global kb (decisions D34, D35).

The calendar keeps only each student's own events and preferences in JSON. What is the same for every student is
read from Postgres, read-only:

- ``kb.academic_event``: the academic calendar. Only the kinds in ``calendar.institute_events`` of
  config/thresholds.yaml become events on every student's calendar (today: mid-sem and end-sem exams, breaks).
  Class times are never institute events: the student tells the buddy and they go into the student's calendar.
- ``kb.competitive_exam``: GATE, GRE, ... Never put on a calendar automatically. ``exam_options`` lists the ones
  matching a student's goal tags; an exam the student picks becomes an event in their own calendar
  (``CalendarService.add_exam``).

Without a reachable database the calendar still works on the student's own events: ``events()`` and ``exams()``
return nothing and ``status()`` says why, so the gap is visible instead of silent.
"""
from __future__ import annotations

import functools
import logging
import os
import threading
import time
from datetime import date, datetime, time as dtime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

from .models import BusyStatus, CalendarEvent, EventImpact, EventPrep, EventType, LockLevel

log = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[2]
THRESHOLDS = REPO / "config" / "thresholds.yaml"
SOURCE_ACADEMIC = "ACADEMIC_KB"   # CalendarEvent.source of an institute event read from kb.academic_event
SOURCE_EXAM = "EXAM_KB"           # ... of an exam the student added from kb.competitive_exam

_DEFAULT_CFG: Dict[str, Any] = {
    "audiences": [None, "Students"],
    "kinds": {"MID_SEM_EXAM": {"busy": True}, "END_SEM_EXAM": {"busy": True}, "BREAK": {"busy": False}},
}


@functools.lru_cache(maxsize=2)
def _thresholds_at(mtime_ns: int) -> Dict[str, Any]:
    import yaml
    return yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8")) or {}


def calendar_config() -> Dict[str, Any]:
    """``calendar`` from config/thresholds.yaml (CLAUDE.md 5), defaults when the file or key is absent. The file is
    parsed once per change, not on every replan."""
    try:
        cfg = _thresholds_at(THRESHOLDS.stat().st_mtime_ns).get("calendar") or {}
    except Exception:  # noqa: BLE001
        cfg = {}
    inst = {**_DEFAULT_CFG, **(cfg.get("institute_events") or {})}
    return {"institute_events": inst, "refresh_s": float(cfg.get("refresh_s", 30))}


def _default_url() -> str:
    from backend.app.db.database import kb_database_url  # KB_DATABASE_URL, DATABASE_URL, else the dev Postgres
    return kb_database_url()


def _tz() -> ZoneInfo:
    return ZoneInfo(os.getenv("DB_TIMEZONE", "Asia/Kolkata"))


class InstituteSource:
    """Cached, read-only access to the institute tables. ``url`` may be a string or a callable returning one,
    resolved on first use, so a calendar that never needs institute data never needs a database."""

    def __init__(self, url: Optional[str | Callable[[], str]] = None):
        self._url = url
        self._events: List[CalendarEvent] = []
        self._exams: List[Dict[str, Any]] = []
        self._loaded_at: Optional[float] = None
        self._error: Optional[str] = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ loading
    def _resolve(self) -> str:
        u = self._url if self._url is not None else _default_url
        return u() if callable(u) else u

    def refresh(self, force: bool = False) -> None:
        cfg = calendar_config()
        with self._lock:  # a second caller waits for the first load instead of reading an empty cache as fresh
            if not force and self._loaded_at is not None and time.monotonic() - self._loaded_at < cfg["refresh_s"]:
                return
            try:
                self._load(cfg)
            finally:
                self._loaded_at = time.monotonic()

    def _load(self, cfg: Dict[str, Any]) -> None:
        try:
            import psycopg
            from psycopg.rows import dict_row
            with psycopg.connect(self._resolve(), row_factory=dict_row, autocommit=True) as c:
                ev_rows = c.execute(
                    "SELECT event_id, term_alias, kind, activity, audience, start_date, end_date "
                    "FROM kb.academic_event WHERE invalid_at IS NULL ORDER BY start_date, ord").fetchall()
                ex_rows = c.execute(
                    "SELECT exam_id, name, stage, registration_open, registration_close, exam_date, goal_tags, "
                    "prep_lead_days, source_url FROM kb.competitive_exam WHERE invalid_at IS NULL "
                    "ORDER BY exam_date NULLS LAST, ord").fetchall()
        except Exception as e:  # noqa: BLE001  no database: own events still work; status() reports the gap
            self._error = f"{type(e).__name__}: {e}"
            log.warning("calendar: institute events unavailable (%s)", self._error)
            self._events, self._exams = [], []
            return
        self._error = None
        self._events = self._to_events(ev_rows, cfg["institute_events"])
        self._exams = [dict(r) for r in ex_rows]

    @staticmethod
    def _to_events(rows: List[Dict[str, Any]], cfg: Dict[str, Any]) -> List[CalendarEvent]:
        kinds: Dict[str, Any] = cfg.get("kinds") or {}
        audiences = set(cfg.get("audiences") or [None])
        tz = _tz()
        # a term's exams and breaks reach the calendars only once its classes have started: during the winter break
        # the next term is being planned, not sat (a term without a classes-start row is shown as before)
        today = __import__("demo_clock").now(tz).date()  # DEMO_TODAY: the demo's date
        begins: Dict[Any, date] = {}
        for r in rows:
            if r["kind"] == "CLASSES_START":
                begins[r["term_alias"]] = min(begins.get(r["term_alias"], r["start_date"]), r["start_date"])
        out = []
        for r in rows:
            if r["kind"] not in kinds or r["audience"] not in audiences:
                continue
            if begins.get(r.get("term_alias"), today) > today:
                continue
            busy = bool((kinds[r["kind"]] or {}).get("busy", True))
            factor = (kinds[r["kind"]] or {}).get("goal_hours_factor")
            extra = {"impact": EventImpact(goal_hours_factor=float(factor))} if factor is not None else {}
            out.append(CalendarEvent(**extra,
                event_id=r["event_id"], student_id="ALL", type=EventType.ACADEMIC, subtype=r["kind"],
                title=r["activity"],
                start=datetime.combine(r["start_date"], dtime(0, 0), tz),
                end=datetime.combine(r["end_date"], dtime(23, 59, 59), tz),
                all_day=True, busy=BusyStatus.BUSY if busy else BusyStatus.FREE,
                # an exam window is HARD (no one moves it) even when it does not block study time
                lock=LockLevel.HARD if (kinds[r["kind"]] or {}).get("lock", "HARD" if busy else "SOFT") == "HARD"
                else LockLevel.SOFT,
                source=SOURCE_ACADEMIC, created_by="INSTITUTE"))
        return out

    # ------------------------------------------------------------------ reads
    def events(self) -> List[CalendarEvent]:
        self.refresh()
        return list(self._events)

    def exams(self) -> List[Dict[str, Any]]:
        self.refresh()
        return [dict(x) for x in self._exams]

    def exam(self, exam_id: str) -> Optional[Dict[str, Any]]:
        return next((x for x in self.exams() if x["exam_id"] == exam_id), None)

    def status(self) -> Dict[str, Any]:
        self.refresh()
        return {"available": self._error is None, "error": self._error,
                "institute_events": len(self._events), "competitive_exams": len(self._exams)}


def exam_event(student_id: str, exam: Dict[str, Any]) -> CalendarEvent:
    """The calendar event for an exam the student chose (same shape the old EXAM seeds had)."""
    start = exam["exam_date"]
    if isinstance(start, str):
        start = datetime.fromisoformat(start)
    if isinstance(start, date) and not isinstance(start, datetime):
        start = datetime.combine(start, dtime(9, 0), _tz())
    end = start.replace(hour=start.hour + 3) if start.hour <= 20 else start.replace(hour=23, minute=59)
    return CalendarEvent(
        event_id=f"evt_{exam['exam_id']}", student_id=student_id, type=EventType.COMPETITIVE_EXAM,
        title=exam["name"], start=start, end=end, lock=LockLevel.HARD, source=SOURCE_EXAM, created_by="STUDENT",
        prep=EventPrep(lead_days=int(exam.get("prep_lead_days") or 30), est_hours=20.0),
        tags=list(exam.get("goal_tags") or []))
