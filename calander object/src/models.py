"""
Data models for the Calendar Object using Pydantic.
Complies with section 5.2 of the design document.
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

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class LockLevel(str, Enum):
    HARD = "HARD"
    SOFT = "SOFT"
    FLEXIBLE = "FLEXIBLE"


class EventType(str, Enum):
    ACADEMIC = "ACADEMIC"
    COURSE = "COURSE"
    COMPETITIVE_EXAM = "COMPETITIVE_EXAM"
    CAREER = "CAREER"
    CAMPUS = "CAMPUS"
    MISC = "MISC"
    GOAL_CHECKPOINT = "GOAL_CHECKPOINT"
    STUDY_BLOCK = "STUDY_BLOCK"
    ASSESSMENT = "ASSESSMENT"


class BusyStatus(str, Enum):
    BUSY = "BUSY"
    FREE = "FREE"


class EventStatus(str, Enum):
    SCHEDULED = "SCHEDULED"
    DONE = "DONE"
    MISSED = "MISSED"
    CANCELLED = "CANCELLED"
    RESCHEDULED = "RESCHEDULED"


class EventLinks(BaseModel):
    course_code: Optional[str] = None
    topic_ids: List[str] = Field(default_factory=list)
    skill_ids: List[str] = Field(default_factory=list)
    goal_ids: List[str] = Field(default_factory=list)
    # a planner block's item (D79): what the app opens from the block (practice set, resource, goal resource)
    ref_id: Optional[str] = None
    kind: Optional[str] = None


class EventPrep(BaseModel):
    lead_days: int = 0
    est_hours: float = 0.0


class EventImpact(BaseModel):
    goal_hours_factor: float = 1.0


class CalendarEvent(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    event_id: str
    student_id: str
    type: EventType
    subtype: Optional[str] = None
    title: str
    start: datetime
    end: datetime
    all_day: bool = False
    rrule: Optional[str] = None
    busy: BusyStatus = BusyStatus.BUSY
    lock: LockLevel
    links: EventLinks = Field(default_factory=EventLinks)
    prep: EventPrep = Field(default_factory=EventPrep)
    impact: EventImpact = Field(default_factory=EventImpact)
    status: EventStatus = EventStatus.SCHEDULED
    source: str
    created_by: str
    plan_version: Optional[int] = None
    version: int = 1
    valid_from: datetime = Field(default_factory=lambda: _clock.now())
    invalid_at: Optional[datetime] = None
    actual_minutes: Optional[int] = None  # a study block done: the minutes the student says it took (D134)
    tags: List[str] = Field(default_factory=list)  # e.g. a competitive exam's goal_tags (core_che, ms_abroad)


class StudentCalendarFile(BaseModel):
    student_id: str
    version: int = 1
    last_updated: datetime = Field(default_factory=lambda: _clock.now())
    active_events: List[CalendarEvent] = Field(default_factory=list)
    event_history: List[CalendarEvent] = Field(default_factory=list)


class StudentPreferences(BaseModel):
    hours_per_week: int = 20
    preferred_daily_window: List[int] = Field(default_factory=lambda: [8, 22])  # 08:00 to 22:00
    min_session_minutes: int = 30
    max_session_minutes: int = 120
    blackout_event_types: List[EventType] = Field(default_factory=lambda: [EventType.ACADEMIC])


class FreeSlot(BaseModel):
    start: datetime
    end: datetime
    minutes: int


class Conflict(BaseModel):
    event_ids: List[str]
    kind: str  # OVERLAP | PREP_DEFICIT | LOCK_VIOLATION
    description: str
    suggestion: Optional[str] = None


class ProposedChange(BaseModel):
    action: str  # CREATE | UPDATE | CANCEL
    event_id: Optional[str] = None
    event_data: Optional[Dict[str, Any]] = None
    patch: Optional[Dict[str, Any]] = None
    expected_version: Optional[int] = None
    reason: Optional[str] = None


class ProposalResult(BaseModel):
    diff: Dict[str, Any]
    conflicts: List[Conflict]
    needs_confirmation: bool
