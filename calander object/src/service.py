"""
Calendar Service: High-Level Unified API for the Calendar Object.
Implements all agent tool APIs specified in section 5.4 of the design document.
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

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from .derived_views import DerivedViewsEngine
from .event_bus import EventBus
from .json_store import JSONCalendarStore
from .lock_manager import LockManager, LockViolationError
from .models import (
    CalendarEvent,
    StudentPreferences,
    Conflict,
    EventStatus,
    EventType,
    FreeSlot,
    ProposalResult,
    ProposedChange,
)


class CalendarService:
    def __init__(
        self,
        store: Optional[JSONCalendarStore] = None,
        event_bus: Optional[EventBus] = None,
    ):
        self.store = store or JSONCalendarStore()
        self.event_bus = event_bus or EventBus()

    # --- Preferences ---
    PREFERENCE_FIELDS = ("hours_per_week", "preferred_daily_window", "min_session_minutes", "max_session_minutes",
                         "blackout_event_types")

    def update_preferences(self, student_id: str, patch: Dict[str, Any]) -> StudentPreferences:
        """Merge ``patch`` into the student's calendar preferences (validated; unknown fields refused)."""
        unknown = set(patch) - set(self.PREFERENCE_FIELDS)
        if unknown:
            raise ValueError(f"unknown preference fields {sorted(unknown)}; allowed: {list(self.PREFERENCE_FIELDS)}")
        cur = self.store.load_preferences(student_id).model_dump()
        new = StudentPreferences.model_validate({**cur, **patch})
        lo, hi = new.preferred_daily_window
        if not 0 <= lo < hi <= 24:
            raise ValueError("preferred_daily_window must be [start_hour, end_hour] within 0-24, start < end")
        if new.min_session_minutes > new.max_session_minutes:
            raise ValueError("min_session_minutes cannot exceed max_session_minutes")
        self.store.save_preferences(student_id, new)
        return new

    # --- Agent Tool APIs ---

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
        """calendar.query: Reads active events matching specified filters."""
        return self.store.query(
            student_id=student_id,
            from_dt=from_dt,
            to_dt=to_dt,
            types=types,
            goal_id=goal_id,
            course_code=course_code,
            status=status,
            include_seeds=include_seeds,
        )

    def free_slots(
        self,
        student_id: str,
        from_dt: datetime,
        to_dt: datetime,
        min_minutes: int = 30,
        preferred_daily_window: Tuple[int, int] = (8, 22),
    ) -> List[FreeSlot]:
        """calendar.free_slots: Computes net open study windows."""
        events = self.store.query(
            student_id=student_id,
            from_dt=from_dt,
            to_dt=to_dt,
            include_seeds=True,
        )
        return DerivedViewsEngine.calculate_free_slots(
            events=events,
            from_dt=from_dt,
            to_dt=to_dt,
            min_minutes=min_minutes,
            preferred_daily_window=preferred_daily_window,
        )

    def conflicts(
        self,
        student_id: str,
        from_dt: Optional[datetime] = None,
        to_dt: Optional[datetime] = None,
    ) -> List[Conflict]:
        """calendar.conflicts: Detects overlapping busy events."""
        events = self.store.query(
            student_id=student_id,
            from_dt=from_dt,
            to_dt=to_dt,
            include_seeds=True,
        )
        return DerivedViewsEngine.detect_conflicts(events)

    def load_curve(
        self,
        student_id: str,
        week_start: datetime,
        week_end: datetime,
    ) -> float:
        """Computes goal_hours_factor for the week based on HARD exam load."""
        events = self.store.query(
            student_id=student_id,
            from_dt=week_start,
            to_dt=week_end,
            include_seeds=True,
        )
        return DerivedViewsEngine.calculate_load_curve(events, week_start, week_end)

    def deadline_horizon(
        self,
        student_id: str,
        from_dt: datetime,
        horizon_days: int = 14,
    ) -> List[Dict[str, Any]]:
        """Returns upcoming HARD events with preparation windows."""
        events = self.store.query(
            student_id=student_id,
            include_seeds=True,
        )
        return DerivedViewsEngine.calculate_deadline_horizon(events, from_dt, horizon_days)

    # --- Competitive exams (D35): suggested by goal, added only when the student chooses ---

    def exam_options(self, student_id: str, goal_tags: Optional[set] = None,
                     now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Exams from kb.competitive_exam that fit the student's goal tags (all exams when ``goal_tags`` is None),
        not yet past, each marked ``added`` when it is already on the student's calendar."""
        from .institute import exam_event
        out = []
        for x in self.store.institute.exams():
            tags = set(x.get("goal_tags") or [])
            if goal_tags is not None and not (tags & set(goal_tags)):
                continue
            if x.get("exam_date") is None:
                continue
            ev = exam_event(student_id, x)
            if now is not None and ev.end < now:
                continue
            out.append({"exam_id": x["exam_id"], "name": x["name"], "exam_date": ev.start.isoformat(),
                        "registration_open": str(x["registration_open"]) if x.get("registration_open") else None,
                        "registration_close": str(x["registration_close"]) if x.get("registration_close") else None,
                        "goal_tags": sorted(tags), "prep_lead_days": ev.prep.lead_days,
                        "source_url": x.get("source_url"),
                        "added": self.store.get_active_event(student_id, ev.event_id) is not None})
        return out

    def add_exam(self, student_id: str, exam_id: str) -> CalendarEvent:
        """Put an exam the student chose on their calendar. Idempotent: adding it twice returns the same event."""
        from .institute import exam_event
        x = self.store.institute.exam(exam_id)
        if x is None:
            raise ValueError(f"unknown competitive exam {exam_id!r}")
        if x.get("exam_date") is None:
            raise ValueError(f"exam {exam_id!r} has no date yet")
        ev = exam_event(student_id, x)
        existing = self.store.get_active_event(student_id, ev.event_id)
        if existing is not None:
            return existing
        return self.create_event(ev, actor="STUDENT", is_student_confirmed=True)

    def _publish_calendar_changed(
        self,
        action: str,
        event: CalendarEvent,
        actor: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Broadcast non-sensitive metadata on calendar mutations so downstream planners can skip self-writes."""
        payload: Dict[str, Any] = {
            "action": action,
            "student_id": event.student_id,
            "event_id": event.event_id,
            "version": event.version,
            "actor": actor,
            "type": event.type.value,
            "status": event.status.value,
            "busy": event.busy.value,
        }
        if extra:
            payload.update(extra)
        self.event_bus.publish("calendar.changed", payload)

    def create_event(
        self,
        event: CalendarEvent,
        actor: str = "SYSTEM",
        is_student_confirmed: bool = False,
    ) -> CalendarEvent:
        """calendar.create_event: Validates lock permissions and saves to JSON."""
        LockManager.check_create_permission(
            event=event,
            actor=actor,
            is_student_confirmed=is_student_confirmed,
        )
        created = self.store.create_event(event)
        self._publish_calendar_changed("CREATE", created, actor, {"subtype": created.subtype})
        return created

    def update_event(
        self,
        student_id: str,
        event_id: str,
        patch: Dict[str, Any],
        expected_version: int,
        actor: str = "SYSTEM",
        is_student_confirmed: bool = False,
    ) -> CalendarEvent:
        """calendar.update_event: Enforces locks and version check, persists to JSON."""
        active_event = self.store.get_active_event(student_id, event_id)
        if not active_event:
            raise ValueError(f"Active event '{event_id}' not found.")

        LockManager.check_mutation_permission(
            event=active_event,
            actor=actor,
            is_student_confirmed=is_student_confirmed,
        )

        # D134: a study block marked done while it is still running ends now, so the time it took is the time studied
        # (the recommender's learning rate reads it). Marked done after its end, or before its start, it keeps its length.
        if (patch.get("status") in ("DONE", EventStatus.DONE) and "end" not in patch and "actual_minutes" not in patch
                and active_event.type == EventType.STUDY_BLOCK and active_event.status != EventStatus.DONE):
            now = _clock.now()
            if active_event.start.tzinfo is None:
                now = now.replace(tzinfo=None)
            if active_event.start < now < active_event.end:
                patch = {**patch, "end": now}

        updated = self.store.update_event(
            student_id=student_id,
            event_id=event_id,
            patch=patch,
            expected_version=expected_version,
        )

        self._publish_calendar_changed("UPDATE", updated, actor)
        return updated

    def cancel_event(
        self,
        student_id: str,
        event_id: str,
        reason: str = "",
        actor: str = "SYSTEM",
        is_student_confirmed: bool = False,
    ) -> CalendarEvent:
        """calendar.cancel_event: Soft delete preserving history in JSON."""
        active_event = self.store.get_active_event(student_id, event_id)
        if not active_event:
            raise ValueError(f"Active event '{event_id}' not found.")

        LockManager.check_mutation_permission(
            event=active_event,
            actor=actor,
            is_student_confirmed=is_student_confirmed,
        )

        cancelled = self.store.cancel_event(student_id, event_id, reason)

        self._publish_calendar_changed("CANCEL", cancelled, actor, {"reason": reason})
        return cancelled

    def propose_changes(
        self,
        student_id: str,
        changes: List[ProposedChange],
        dry_run: bool = True,
    ) -> ProposalResult:
        """calendar.propose_changes: In-memory simulation with zero disk writes."""
        active_events = self.store.query(student_id=student_id, include_seeds=True)
        return LockManager.simulate_proposal(
            active_events=active_events,
            changes=changes,
        )

    def check_missed_events(
        self,
        student_id: str,
        current_time: Optional[datetime] = None,
    ) -> List[str]:
        """
        Background auditor: Detects STUDY_BLOCK and ASSESSMENT events that ended
        without reaching DONE status. Marks them MISSED and emits event.missed.
        """
        now = current_time or _clock.now()
        events = self.store.query(student_id=student_id, include_seeds=False)
        missed_ids: List[str] = []

        for ev in events:
            if (
                ev.type in (EventType.STUDY_BLOCK, EventType.ASSESSMENT)
                and ev.status == EventStatus.SCHEDULED
                and ev.end < now
            ):
                self.store.update_event(
                    student_id=student_id,
                    event_id=ev.event_id,
                    patch={"status": EventStatus.MISSED},
                    expected_version=ev.version,
                )
                missed_ids.append(ev.event_id)
                self.event_bus.publish(
                    "event.missed",
                    {
                        "student_id": student_id,
                        "event_id": ev.event_id,
                        "type": ev.type.value,
                        "title": ev.title,
                        "end": ev.end.isoformat(),
                    },
                )

        return missed_ids

