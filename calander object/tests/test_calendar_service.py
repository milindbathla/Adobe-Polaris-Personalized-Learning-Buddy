"""
Test Suite for Pure-JSON Calendar Object.
Executes the comprehensive testing plan specified in calander_object.md.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

# Add parent directory of 'src' to sys.path so imports work regardless of folder naming
current_dir = Path(__file__).resolve().parent
calander_obj_dir = current_dir.parent
sys.path.insert(0, str(calander_obj_dir))

from src.models import (
    BusyStatus,
    CalendarEvent,
    EventPrep,
    EventStatus,
    EventType,
    LockLevel,
    ProposedChange,
)
from src.json_store import (
    ConcurrencyConflictError,
    JSONCalendarStore,
)
from src.lock_manager import LockViolationError
from src.event_bus import EventBus
from src.service import CalendarService


@pytest.fixture
def temp_calendar_service(tmp_path):
    """Sets up an isolated CalendarService with a temporary data directory."""
    store = JSONCalendarStore(base_data_dir=tmp_path)
    bus = EventBus()
    service = CalendarService(store=store, event_bus=bus)
    return service, tmp_path


# --- 1. Pure-JSON Storage & Bi-Temporal Versioning Tests ---

def test_json_create_and_disk_persistence(temp_calendar_service):
    """Verify event creation and persistence to disk in calendar.json."""
    service, data_dir = temp_calendar_service
    now = datetime.now(timezone.utc)

    ev = CalendarEvent(
        event_id="evt_test_01",
        student_id="S2001",
        type=EventType.COURSE,
        title="Fluid Mechanics Quiz",
        start=now,
        end=now + timedelta(hours=1),
        lock=LockLevel.HARD,
        source="COURSE_SEED",
        created_by="SYSTEM",
    )
    created = service.create_event(ev)

    assert created.version == 1
    assert created.status == EventStatus.SCHEDULED
    assert created.invalid_at is None

    # Verify JSON file on disk
    json_path = data_dir / "students" / "S2001" / "calendar.json"
    assert json_path.exists()
    with open(json_path, "r", encoding="utf-8") as f:
        file_data = json.load(f)

    assert file_data["student_id"] == "S2001"
    assert len(file_data["active_events"]) == 1
    assert file_data["active_events"][0]["event_id"] == "evt_test_01"
    assert len(file_data["event_history"]) == 0


def test_bitemporal_version_archiving_in_json(temp_calendar_service):
    """Verify that updates archive old version to event_history with invalid_at timestamp."""
    service, data_dir = temp_calendar_service
    now = datetime.now(timezone.utc)

    ev = CalendarEvent(
        event_id="evt_study_v",
        student_id="S2001",
        type=EventType.STUDY_BLOCK,
        title="Distillation Calculations",
        start=now,
        end=now + timedelta(hours=2),
        lock=LockLevel.FLEXIBLE,
        source="PLANNER",
        created_by="SYSTEM",
    )
    service.create_event(ev)

    # Perform update
    updated = service.update_event(
        student_id="S2001",
        event_id="evt_study_v",
        patch={"title": "Distillation Advanced Calculations"},
        expected_version=1,
    )

    assert updated.version == 2
    assert updated.title == "Distillation Advanced Calculations"
    assert updated.invalid_at is None

    # Inspect JSON on disk directly
    json_path = data_dir / "students" / "S2001" / "calendar.json"
    with open(json_path, "r", encoding="utf-8") as f:
        disk_data = json.load(f)

    assert len(disk_data["active_events"]) == 1
    assert disk_data["active_events"][0]["version"] == 2
    assert disk_data["active_events"][0]["title"] == "Distillation Advanced Calculations"

    assert len(disk_data["event_history"]) == 1
    assert disk_data["event_history"][0]["version"] == 1
    assert disk_data["event_history"][0]["title"] == "Distillation Calculations"
    assert disk_data["event_history"][0]["invalid_at"] is not None


def test_cancel_event_soft_delete_in_json(temp_calendar_service):
    """Verify that cancelling an event marks status as CANCELLED and archives previous version."""
    service, data_dir = temp_calendar_service
    now = datetime.now(timezone.utc)

    ev = CalendarEvent(
        event_id="evt_cancel_me",
        student_id="S2001",
        type=EventType.STUDY_BLOCK,
        title="Extra Reading",
        start=now,
        end=now + timedelta(hours=1),
        lock=LockLevel.FLEXIBLE,
        source="PLANNER",
        created_by="SYSTEM",
    )
    service.create_event(ev)

    cancelled = service.cancel_event(
        student_id="S2001",
        event_id="evt_cancel_me",
        reason="No longer needed",
    )

    assert cancelled.status == EventStatus.CANCELLED
    assert cancelled.version == 2

    # Verify disk state
    json_path = data_dir / "students" / "S2001" / "calendar.json"
    with open(json_path, "r", encoding="utf-8") as f:
        disk_data = json.load(f)

    assert len(disk_data["active_events"]) == 1
    assert disk_data["active_events"][0]["status"] == "CANCELLED"
    assert len(disk_data["event_history"]) == 1


def test_optimistic_locking_conflict(temp_calendar_service):
    """Verify that updating with stale expected_version throws error and leaves JSON untouched."""
    service, data_dir = temp_calendar_service
    now = datetime.now(timezone.utc)

    ev = CalendarEvent(
        event_id="evt_race",
        student_id="S2001",
        type=EventType.STUDY_BLOCK,
        title="Heat Transfer",
        start=now,
        end=now + timedelta(hours=1),
        lock=LockLevel.FLEXIBLE,
        source="PLANNER",
        created_by="SYSTEM",
    )
    service.create_event(ev)

    # First update moves version to 2
    service.update_event(
        student_id="S2001",
        event_id="evt_race",
        patch={"title": "Heat Transfer Part 1"},
        expected_version=1,
    )

    # Second update using stale expected_version=1 must fail
    with pytest.raises(ConcurrencyConflictError):
        service.update_event(
            student_id="S2001",
            event_id="evt_race",
            patch={"title": "Heat Transfer Stale"},
            expected_version=1,
        )


def test_hard_lock_guard_protection(temp_calendar_service):
    """Verify that non-student actors cannot modify HARD lock events."""
    service, _ = temp_calendar_service
    now = datetime.now(timezone.utc)

    ev = CalendarEvent(
        event_id="evt_midsem",
        student_id="S2001",
        type=EventType.ACADEMIC,
        title="Mid-Sem Exam",
        start=now,
        end=now + timedelta(hours=3),
        lock=LockLevel.HARD,
        source="ACADEMIC_SEED",
        created_by="INSTITUTE",
    )
    service.create_event(ev)

    with pytest.raises(LockViolationError):
        service.update_event(
            student_id="S2001",
            event_id="evt_midsem",
            patch={"title": "Rescheduled Mid-Sem"},
            expected_version=1,
            actor="AGENT",
        )


# --- 2. Derived Views & Algorithmic Tests ---

def test_rrule_expansion_mwf(temp_calendar_service):
    """Verify RRULE recurrence expansion expands MWF lectures across weeks."""
    service, _ = temp_calendar_service
    tz = timezone.utc
    base_monday = datetime(2027, 2, 1, 10, 0, tzinfo=tz)

    ev = CalendarEvent(
        event_id="evt_mwf_class",
        student_id="S2001",
        type=EventType.COURSE,
        title="Chemical Reaction Engineering",
        start=base_monday,
        end=base_monday + timedelta(hours=1),
        rrule="FREQ=WEEKLY;BYDAY=MO,WE,FR;UNTIL=20270228T235959Z",
        lock=LockLevel.HARD,
        source="COURSE_SEED",
        created_by="SYSTEM",
    )
    service.create_event(ev)

    # Query 2 weeks (Feb 1 to Feb 14) -> 2 weeks of MWF = 6 class sessions
    from_dt = base_monday
    to_dt = base_monday + timedelta(days=13, hours=23)

    # When querying free slots, RRULE expansion automatically treats those slots as BUSY
    slots = service.free_slots(
        student_id="S2001",
        from_dt=from_dt,
        to_dt=to_dt,
        min_minutes=30,
        preferred_daily_window=(9, 12),
    )

    # On MWF days, 10:00 to 11:00 is occupied, leaving 09:00-10:00 (60m) and 11:00-12:00 (60m)
    mwf_morning_slots = [s for s in slots if s.start.hour in (9, 11)]
    assert len(mwf_morning_slots) >= 12  # 2 slots * 6 MWF days = 12


def test_free_slots_interval_arithmetic(temp_calendar_service):
    """Verify free_slots correctly subtracts classes and lab times from daily windows."""
    service, _ = temp_calendar_service
    tz = timezone.utc
    base_date = datetime(2027, 2, 10, 0, 0, tzinfo=tz)

    from_dt = base_date.replace(hour=8)
    to_dt = base_date.replace(hour=18)

    # Class 10:00 to 12:00
    ev1 = CalendarEvent(
        event_id="evt_c1",
        student_id="S2001",
        type=EventType.COURSE,
        title="Fluid Mechanics",
        start=base_date.replace(hour=10),
        end=base_date.replace(hour=12),
        lock=LockLevel.HARD,
        source="COURSE_SEED",
        created_by="SYSTEM",
    )
    # Lab 14:00 to 16:00
    ev2 = CalendarEvent(
        event_id="evt_l1",
        student_id="S2001",
        type=EventType.COURSE,
        title="Fluid Mechanics Lab",
        start=base_date.replace(hour=14),
        end=base_date.replace(hour=16),
        lock=LockLevel.HARD,
        source="COURSE_SEED",
        created_by="SYSTEM",
    )
    service.create_event(ev1)
    service.create_event(ev2)

    slots = service.free_slots(
        student_id="S2001",
        from_dt=from_dt,
        to_dt=to_dt,
        min_minutes=30,
        preferred_daily_window=(8, 18),
    )

    assert len(slots) == 3
    assert slots[0].minutes == 120
    assert slots[0].start == base_date.replace(hour=8)
    assert slots[0].end == base_date.replace(hour=10)

    assert slots[1].minutes == 120
    assert slots[1].start == base_date.replace(hour=12)
    assert slots[1].end == base_date.replace(hour=14)

    assert slots[2].minutes == 120
    assert slots[2].start == base_date.replace(hour=16)
    assert slots[2].end == base_date.replace(hour=18)


def test_load_curve_exam_dampening(temp_calendar_service):
    """Verify that heavy HARD exam loads drop goal_hours_factor to 0.50."""
    service, _ = temp_calendar_service
    tz = timezone.utc
    week_start = datetime(2027, 2, 15, 0, 0, tzinfo=tz)
    week_end = week_start + timedelta(days=7)

    # Add 25 hours of HARD exams across 5 days (5 hrs/day)
    for i in range(5):
        ev = CalendarEvent(
            event_id=f"evt_exam_{i}",
            student_id="S2001",
            type=EventType.ACADEMIC,
            title=f"Exam Paper {i}",
            start=week_start + timedelta(days=i, hours=9),
            end=week_start + timedelta(days=i, hours=14),
            lock=LockLevel.HARD,
            source="ACADEMIC_SEED",
            created_by="INSTITUTE",
        )
        service.create_event(ev)

    factor = service.load_curve(
        student_id="S2001",
        week_start=week_start,
        week_end=week_end,
    )
    assert factor == 0.50


def test_deadline_horizon_prep_scan(temp_calendar_service):
    """Verify deadline_horizon scans upcoming HARD events with prep lead times."""
    service, _ = temp_calendar_service
    tz = timezone.utc
    now = datetime(2027, 2, 1, 0, 0, tzinfo=tz)
    exam_date = now + timedelta(days=8)

    ev = CalendarEvent(
        event_id="evt_gate_exam",
        student_id="S2001",
        type=EventType.COMPETITIVE_EXAM,
        title="GATE 2027",
        start=exam_date,
        end=exam_date + timedelta(hours=3),
        lock=LockLevel.HARD,
        prep=EventPrep(lead_days=5, est_hours=12.0),
        source="EXAM_SEED",
        created_by="SYSTEM",
    )
    service.create_event(ev)

    horizon = service.deadline_horizon(
        student_id="S2001",
        from_dt=now,
        horizon_days=14,
    )

    assert len(horizon) == 1
    item = horizon[0]
    assert item["event_id"] == "evt_gate_exam"
    assert item["lead_days"] == 5
    assert item["est_hours"] == 12.0
    assert item["prep_window_start"] == exam_date - timedelta(days=5)


def test_conflict_detection_in_memory(temp_calendar_service):
    """Verify that overlapping busy events are detected and reported."""
    service, _ = temp_calendar_service
    tz = timezone.utc
    base = datetime(2027, 2, 12, 10, 0, tzinfo=tz)

    ev1 = CalendarEvent(
        event_id="evt_lab_a",
        student_id="S2001",
        type=EventType.COURSE,
        title="Unit Operations Lab",
        start=base,
        end=base + timedelta(hours=3),
        lock=LockLevel.HARD,
        source="COURSE_SEED",
        created_by="SYSTEM",
    )
    ev2 = CalendarEvent(
        event_id="evt_hack",
        student_id="S2001",
        type=EventType.CAMPUS,
        title="Robotics Hackathon Prep",
        start=base + timedelta(hours=2),  # 1 hour clash
        end=base + timedelta(hours=4),
        lock=LockLevel.SOFT,
        source="STUDENT",
        created_by="STUDENT",
    )
    service.create_event(ev1)
    service.create_event(ev2)

    conflicts = service.conflicts("S2001")
    assert len(conflicts) == 1
    assert "evt_lab_a" in conflicts[0].event_ids
    assert "evt_hack" in conflicts[0].event_ids
    assert conflicts[0].kind == "OVERLAP"


# --- 3. Agent Tool & Zero-I/O Dry-Run Tests ---

def test_propose_changes_dry_run_zero_disk_io(temp_calendar_service):
    """Verify dry_run returns diff preview without modifying the disk JSON file."""
    service, data_dir = temp_calendar_service
    tz = timezone.utc
    now = datetime(2027, 2, 20, 10, 0, tzinfo=tz)

    # Initialize empty calendar file
    service.store.get_or_load_calendar("S2001")
    json_path = data_dir / "students" / "S2001" / "calendar.json"
    initial_mtime = json_path.stat().st_mtime_ns

    proposal = [
        ProposedChange(
            action="CREATE",
            event_data={
                "event_id": "evt_proposed_01",
                "student_id": "S2001",
                "type": "STUDY_BLOCK",
                "title": "Thermodynamics Review",
                "start": now.isoformat(),
                "end": (now + timedelta(hours=1)).isoformat(),
                "lock": "FLEXIBLE",
                "source": "PLANNER",
                "created_by": "SYSTEM",
            },
        )
    ]

    result = service.propose_changes("S2001", proposal, dry_run=True)

    assert result.diff["created"] == 1
    assert result.diff["total_active_after"] == 1
    assert len(result.conflicts) == 0

    # Ensure disk file was untouched
    assert json_path.stat().st_mtime_ns == initial_mtime
    with open(json_path, "r", encoding="utf-8") as f:
        disk_data = json.load(f)
    assert len(disk_data["active_events"]) == 0


# --- 4. Event Bus & Missed Event Auditor Tests ---

def test_event_bus_and_missed_event_auditor(temp_calendar_service):
    """Verify temporal auditor catches past uncompleted blocks and emits event.missed."""
    service, _ = temp_calendar_service
    tz = timezone.utc
    now = datetime.now(tz)

    missed_events = []
    service.event_bus.subscribe("event.missed", lambda p: missed_events.append(p))

    # Event ended 30 minutes ago
    ev = CalendarEvent(
        event_id="evt_expired_quiz",
        student_id="S2001",
        type=EventType.ASSESSMENT,
        title="Distillation Quiz",
        start=now - timedelta(hours=1),
        end=now - timedelta(minutes=30),
        status=EventStatus.SCHEDULED,
        lock=LockLevel.FLEXIBLE,
        source="ASSESSMENT_ENGINE",
        created_by="SYSTEM",
    )
    service.create_event(ev)

    missed_ids = service.check_missed_events("S2001", current_time=now)

    assert "evt_expired_quiz" in missed_ids
    assert len(missed_events) == 1
    assert missed_events[0]["event_id"] == "evt_expired_quiz"

    # Status in active store is updated to MISSED
    active = service.store.get_active_event("S2001", "evt_expired_quiz")
    assert active.status == EventStatus.MISSED


def test_a_study_block_marked_done_while_running_ends_now(temp_calendar_service):
    """D134: the time studied is start to the moment it was marked done; after its end it keeps its length."""
    service, _ = temp_calendar_service
    now = datetime.now(timezone.utc)
    for eid, start, end in (("evt_early", now - timedelta(minutes=30), now + timedelta(minutes=90)),
                            ("evt_late", now - timedelta(hours=3), now - timedelta(hours=1))):
        service.create_event(CalendarEvent(
            event_id=eid, student_id="S2001", type=EventType.STUDY_BLOCK, title="Topic", start=start, end=end,
            lock=LockLevel.FLEXIBLE, source="PLANNER", created_by="SYSTEM"))
        done = service.update_event("S2001", eid, {"status": EventStatus.DONE}, expected_version=1)
        assert done.status == EventStatus.DONE
        if eid == "evt_early":
            assert timedelta(minutes=29) < done.end - done.start < timedelta(minutes=32)
        else:
            assert done.end == end


def test_typed_hours_replace_the_blocks_length_and_the_recommender_reads_them(temp_calendar_service):
    """D134: "it took me 4 hours" is stored as actual_minutes, even when longer than the block."""
    from recommendation_system.src.calendar_view import CalendarView
    from recommendation_system.src.models import Preferences
    service, _ = temp_calendar_service
    now = datetime.now(timezone.utc)
    service.create_event(CalendarEvent(
        event_id="evt_typed", student_id="S2001", type=EventType.STUDY_BLOCK, title="Topic", start=now - timedelta(hours=3),
        end=now - timedelta(hours=2), lock=LockLevel.FLEXIBLE, source="PLANNER", created_by="SYSTEM",
        links={"topic_ids": ["t_vle"]}))
    done = service.update_event("S2001", "evt_typed", {"status": EventStatus.DONE, "actual_minutes": 240}, expected_version=1)
    assert done.actual_minutes == 240 and done.end == now - timedelta(hours=2)
    assert CalendarView({"active_events": [done.model_dump(mode="json")]}, Preferences(student_id="S2001")).done_study_minutes() == {"t_vle": 240}
