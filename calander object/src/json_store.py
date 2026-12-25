"""
JSON Persistence Store for the Calendar Object: each student's own events and preferences (D34: the calendar is
the one per-student store that stays in JSON). Institute-wide events are read from the global kb (institute.py).
Implements atomic writes, bi-temporal version archiving, and optimistic locking.
"""

from __future__ import annotations

try:
    from . import clock as _clock  # injected clock (CLAUDE.md 5)
except ImportError:  # the file loaded on its own (a test reads models.py standalone): real time
    from datetime import datetime as _dt, timezone as _tz

    class _clock:  # noqa: N801
        @staticmethod
        def now() -> "_dt":
            return __import__("demo_clock").now(_tz.utc)  # DEMO_TODAY: the demo's date

import functools
import inspect
import json
import os
import re
import threading
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

from .institute import InstituteSource
from .recurrence import RecurrenceEngine
from .models import (
    CalendarEvent,
    EventStatus,
    EventType,
    StudentCalendarFile,
    StudentPreferences,
)


class ConcurrencyConflictError(Exception):
    """Raised when expected_version does not match the active event's version."""
    pass


class EventNotFoundError(Exception):
    """Raised when an active event cannot be found."""
    pass


def atomic_write_json(file_path: Path, data: Dict[str, Any]) -> None:
    """
    Writes JSON data using an atomic rename to prevent file corruption.
    Writes to .tmp, flushes, syncs, and atomically replaces target.
    """
    file_path.parent.mkdir(parents=True, exist_ok=True)
    # one temp file per writer: two writers sharing a name could replace the target with a half-written file
    temp_path = file_path.with_suffix(f"{file_path.suffix}.{os.getpid()}.{threading.get_ident()}.tmp")

    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)
        f.flush()
        os.fsync(f.fileno())

    # Windows: an indexer, antivirus or editor holding the target for a moment makes the rename fail with
    # PermissionError (WinError 5); a plan sync then lost its study blocks (CHE_MBA_Y1). Retry briefly.
    import time as _time
    for i in range(6):
        try:
            os.replace(temp_path, file_path)
            return
        except PermissionError:
            if i == 5:
                raise
            _time.sleep(0.05 * (2 ** i))


def _stamp(file_path: Path) -> Optional[tuple[int, int, int]]:
    """Changes whenever the file is replaced or rewritten; None if there is no file."""
    try:
        st = file_path.stat()
    except FileNotFoundError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_size


# Shipped sample students (the seed personas' calendars) live with the other student files in
# data/student_state/samples/calendar. The app's own students are written to a runtime folder (git-ignored), filled
# from those samples on first use: before this, every new student's calendar was written into the repository's sample
# folder, and a database reset left it behind for the next student given the same id (D60).
SAMPLE_STUDENTS_DIR = Path(__file__).resolve().parents[2] / "data" / "student_state" / "samples" / "calendar"
DEFAULT_STUDENTS_DIR = Path(__file__).resolve().parents[2] / "data" / "runtime" / "calendar" / "students"


# a student id names a folder, so it may not walk out of the store
_STUDENT_ID = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9_.:-]{1,128}\Z")


def _per_student(method):
    """Run a read-modify-write of one student's files under that student's lock (the first parameter is the
    student id, or the model carrying it)."""
    first_name = list(inspect.signature(method).parameters)[1]

    @functools.wraps(method)
    def locked(self, *args, **kwargs):
        first = args[0] if args else kwargs[first_name]
        with self.lock(getattr(first, "student_id", first)):
            return method(self, *args, **kwargs)
    return locked


class JSONCalendarStore:
    def __init__(self, base_data_dir: Optional[Path] = None, students_dir: Optional[Path] = None,
                 institute: Optional[InstituteSource] = None):
        """base_data_dir holds seeds/ (caller policies) and students/ when given explicitly. With no base_data_dir,
        seeds come from this package's data/ and students from DEFAULT_STUDENTS_DIR. Institute-wide events come
        from ``institute`` (default: the kb in Postgres)."""
        self.base_data_dir = base_data_dir or (Path(__file__).parent.parent / "data")
        if students_dir is not None:
            self.students_dir = Path(students_dir)
        elif base_data_dir is not None:
            self.students_dir = self.base_data_dir / "students"
        else:
            self.students_dir = DEFAULT_STUDENTS_DIR
            if not self.students_dir.exists() and SAMPLE_STUDENTS_DIR.exists():
                # only the seed personas' samples: the sample folder also holds calendars of students an onboarding
                # run created before D60 (S5000, S5003), which the next student given that id would inherit
                import shutil
                seeds = Path(__file__).resolve().parents[2] / "data" / "student_state" / "seed" / "students"
                keep = {p.stem for p in seeds.glob("*.json")} if seeds.exists() else None
                self.students_dir.mkdir(parents=True, exist_ok=True)
                for p in SAMPLE_STUDENTS_DIR.iterdir():
                    if p.is_dir() and (keep is None or p.name in keep):
                        shutil.copytree(p, self.students_dir / p.name)
        self.seeds_dir = self.base_data_dir / "seeds"

        # In-memory working sets: student_id -> StudentCalendarFile
        self._calendars: Dict[str, StudentCalendarFile] = {}
        # the file each working set came from: another process (gateway, orchestrator) may rewrite it
        self._stamps: Dict[str, Any] = {}
        self._locks: Dict[str, threading.RLock] = defaultdict(threading.RLock)
        self._locks_guard = threading.Lock()
        self._held = threading.local()
        # Institute-wide events (immutable), read from the global kb, never from JSON (D35)
        self.institute = institute or InstituteSource()
        self._seed_events: List[CalendarEvent] = []

    def student_dir(self, student_id: str) -> Path:
        if not _STUDENT_ID.match(student_id or ""):
            raise ValueError(f"invalid student id {student_id!r}: use letters, digits and _ . : -")
        return self.students_dir / student_id

    @contextmanager
    def lock(self, student_id: str) -> Iterator[None]:
        """Re-entrant per-student lock. The file lock covers the other process sharing these files; where fcntl is
        missing (Windows) only the threads of this process are serialised."""
        folder = self.student_dir(student_id)
        with self._locks_guard:
            thread_lock = self._locks[student_id]
        with thread_lock:
            held = self._held.__dict__.setdefault("students", set())
            if fcntl is None or student_id in held:
                yield
                return
            path = folder / ".lock"
            folder.mkdir(parents=True, exist_ok=True)
            with open(path, "w") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
                held.add(student_id)
                try:
                    yield
                finally:
                    held.discard(student_id)

    def load_institute_events(self) -> List[CalendarEvent]:
        """Institute-wide events (mid-sem / end-sem exams, breaks) from kb.academic_event (D35). Competitive exams
        are not among them: a student adds the ones they choose (``CalendarService.add_exam``)."""
        self._seed_events = self.institute.events()
        return list(self._seed_events)

    def seed_events_for(self, student_id: str) -> List[CalendarEvent]:
        """Institute-wide events shown on every student's calendar (re-read from the kb when it changes)."""
        self._seed_events = self.institute.events()
        return list(self._seed_events)

    @_per_student
    def get_or_load_calendar(self, student_id: str) -> StudentCalendarFile:
        """Retrieves calendar from memory, or loads it from calendar.json on disk when the file has changed."""
        file_path = self.student_dir(student_id) / "calendar.json"
        stamp = _stamp(file_path)
        if student_id in self._calendars and stamp == self._stamps.get(student_id):
            return self._calendars[student_id]

        if stamp is not None:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                cal = StudentCalendarFile.model_validate(data)
        else:
            cal = StudentCalendarFile(student_id=student_id)
            self._save_calendar(cal)

        self._calendars[student_id] = cal
        self._stamps[student_id] = stamp if stamp is not None else _stamp(file_path)
        return cal

    def load_preferences(self, student_id: str) -> StudentPreferences:
        """Loads preferences.json for a student or returns default preferences."""
        pref_path = self.student_dir(student_id) / "preferences.json"
        if pref_path.exists():
            with open(pref_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return StudentPreferences.model_validate(data)
        return StudentPreferences(student_id=student_id)

    @_per_student
    def save_preferences(self, student_id: str, prefs: StudentPreferences) -> None:
        """Atomically writes preferences.json for a student."""
        atomic_write_json(self.student_dir(student_id) / "preferences.json", prefs.model_dump(mode="json"))

    def _save_calendar(self, cal: StudentCalendarFile) -> None:
        """Atomically saves the student calendar to disk."""
        cal.last_updated = _clock.now()
        file_path = self.student_dir(cal.student_id) / "calendar.json"
        atomic_write_json(file_path, cal.model_dump())
        self._calendars[cal.student_id] = cal
        self._stamps[cal.student_id] = _stamp(file_path)

    def get_active_event(self, student_id: str, event_id: str) -> Optional[CalendarEvent]:
        cal = self.get_or_load_calendar(student_id)
        for ev in cal.active_events:
            if ev.event_id == event_id and ev.invalid_at is None:
                return ev
        return None

    def get_event_history(self, student_id: str, event_id: str) -> List[CalendarEvent]:
        cal = self.get_or_load_calendar(student_id)
        history = [ev for ev in cal.event_history if ev.event_id == event_id]
        active = self.get_active_event(student_id, event_id)
        if active:
            history.append(active)
        return sorted(history, key=lambda x: x.version)

    @_per_student
    def create_event(self, event: CalendarEvent) -> CalendarEvent:
        cal = self.get_or_load_calendar(event.student_id)

        # Check unique constraint among active events
        if self.get_active_event(event.student_id, event.event_id):
            raise ValueError(f"Active event with ID '{event.event_id}' already exists.")

        now = _clock.now()
        ev_copy = event.model_copy(deep=True)
        ev_copy.version = 1
        ev_copy.valid_from = now
        ev_copy.invalid_at = None

        cal.active_events.append(ev_copy)
        cal.version += 1
        self._save_calendar(cal)
        return ev_copy

    @_per_student
    def update_event(
        self,
        student_id: str,
        event_id: str,
        patch: Dict[str, Any],
        expected_version: int,
    ) -> CalendarEvent:
        cal = self.get_or_load_calendar(student_id)
        active_event = self.get_active_event(student_id, event_id)
        if not active_event:
            raise EventNotFoundError(f"Active event '{event_id}' not found for student '{student_id}'.")

        if active_event.version != expected_version:
            raise ConcurrencyConflictError(
                f"Version conflict on '{event_id}': active version is {active_event.version}, expected {expected_version}."
            )

        now = _clock.now()

        # Remove from active_events and move to event_history with invalid_at timestamp
        cal.active_events = [ev for ev in cal.active_events if ev.event_id != event_id]
        archived_copy = active_event.model_copy(deep=True)
        archived_copy.invalid_at = now
        cal.event_history.append(archived_copy)

        # Build replacement active version
        data = active_event.model_dump()
        for k, v in patch.items():
            if k not in ("id", "version", "valid_from", "invalid_at", "event_id", "student_id"):
                data[k] = v

        data["version"] = expected_version + 1
        data["valid_from"] = now
        data["invalid_at"] = None

        new_event = CalendarEvent.model_validate(data)
        cal.active_events.append(new_event)
        cal.version += 1
        self._save_calendar(cal)
        return new_event

    @_per_student
    def cancel_event(self, student_id: str, event_id: str, reason: str = "") -> CalendarEvent:
        active = self.get_active_event(student_id, event_id)
        if not active:
            raise EventNotFoundError(f"Active event '{event_id}' not found.")

        return self.update_event(
            student_id=student_id,
            event_id=event_id,
            patch={"status": EventStatus.CANCELLED},
            expected_version=active.version,
        )

    def query(
        self,
        student_id: str,
        from_dt: Optional[datetime] = None,
        to_dt: Optional[datetime] = None,
        types: Optional[List[EventType]] = None,
        goal_id: Optional[str] = None,
        course_code: Optional[str] = None,
        status: Optional[EventStatus] = None,
        include_seeds: bool = True,
    ) -> List[CalendarEvent]:
        """Queries all active events matching filter criteria."""
        cal = self.get_or_load_calendar(student_id)
        all_candidates = list(cal.active_events)

        if include_seeds:
            all_candidates.extend(self.seed_events_for(student_id))

        results = []
        for ev in all_candidates:
            if ev.invalid_at is not None:
                continue
            if status and ev.status != status:
                continue
            if types and ev.type not in types:
                continue
            if course_code and ev.links.course_code != course_code:
                continue
            if goal_id and goal_id not in ev.links.goal_ids:
                continue

            # Temporal range check. A series is judged by its occurrences: its own start/end are only the first one.
            if ev.rrule and from_dt:
                until = to_dt or from_dt + timedelta(days=366)
                if not RecurrenceEngine.expand_event(ev, from_dt, until):
                    continue
            elif from_dt and ev.end < from_dt:
                continue
            if to_dt and ev.start > to_dt:
                continue

            results.append(ev)

        return sorted(results, key=lambda x: x.start)

