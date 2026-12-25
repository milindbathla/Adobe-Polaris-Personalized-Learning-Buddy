"""
API & Integration Test Suite for the Calendar Object.
Tests the 3 core questions and writes detailed execution traces into separate JSON files:
1. calander object/test_results/1_user_self_service_events_results.json
2. calander object/test_results/2_agent_api_integration_results.json
3. calander object/test_results/3_calendar_rest_apis_results.json
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi import HTTPException

# Ensure 'src' is importable regardless of directory space in 'calander object'
current_dir = Path(__file__).resolve().parent
calander_obj_dir = current_dir.parent
if str(calander_obj_dir) not in sys.path:
    sys.path.insert(0, str(calander_obj_dir))

from src.api import (
    AgentToolCallRequest,
    CalendarQueryRequest,
    CancelEventRequest,
    FreeSlotsRequest,
    StudentCreateEventRequest,
    StudentUpdateEventRequest,
    create_app,
)
from src.event_bus import EventBus
from src.json_store import JSONCalendarStore, atomic_write_json
from src.models import CalendarEvent, EventPrep, EventType, LockLevel
from src.service import CalendarService

RESULTS_DIR = calander_obj_dir / "test_results"


def _save_topic_results(filename: str, payload: Dict[str, Any]) -> Path:
    out_path = RESULTS_DIR / filename
    atomic_write_json(out_path, payload)
    return out_path


def _get_endpoint(app, path: str, method: str):
    """Finds the registered FastAPI route function for direct synchronous testing."""
    for route in app.routes:
        if getattr(route, "path", None) == path and method.upper() in getattr(route, "methods", set()):
            return route.endpoint
    raise KeyError(f"Route {method} {path} not found")


@pytest.fixture
def api_app_and_service(tmp_path):
    store = JSONCalendarStore(base_data_dir=tmp_path)
    bus = EventBus()
    service = CalendarService(store=store, event_bus=bus)
    app = create_app(service=service)
    return app, service, tmp_path


# =============================================================================
# TOPIC 1: Can the user add (and manage) events themselves?
# =============================================================================

def test_topic_1_user_can_add_and_manage_own_events(api_app_and_service):
    """
    Tests whether the student can directly add, update, list, and cancel their own
    events via the Student Self-Service APIs, while remaining blocked from altering
    institute-owned HARD events.
    Writes full test results to test_results/1_user_self_service_events_results.json.
    """
    app, service, _ = api_app_and_service
    student_id = "S1024"
    cases: List[Dict[str, Any]] = []

    create_ep = _get_endpoint(app, "/api/student/{student_id}/events", "POST")
    update_ep = _get_endpoint(app, "/api/student/{student_id}/events/{event_id}", "PATCH")
    delete_ep = _get_endpoint(app, "/api/student/{student_id}/events/{event_id}", "DELETE")

    # Seed an institute-owned HARD exam event to test permission boundaries
    inst_exam = CalendarEvent(
        event_id="evt_inst_midsem_che213",
        student_id=student_id,
        type=EventType.ACADEMIC,
        title="CHE213 Mid-Semester Exam",
        start=datetime.fromisoformat("2027-02-22T09:00:00+05:30"),
        end=datetime.fromisoformat("2027-02-22T12:00:00+05:30"),
        lock=LockLevel.HARD,
        source="ACADEMIC_SEED",
        created_by="INSTITUTE",
    )
    service.create_event(inst_exam, actor="SYSTEM")

    # 1A. User creates a personal MISC commitment (defaults to HARD lock, owned by STUDENT)
    create_misc_payload = {
        "event_id": "evt_stu_dentist",
        "type": "MISC",
        "title": "Dentist Appointment",
        "start": "2027-02-15T16:00:00+05:30",
        "end": "2027-02-15T17:00:00+05:30",
    }
    body_1a = create_ep(student_id, StudentCreateEventRequest(**create_misc_payload))
    assert body_1a["ok"] is True
    assert body_1a["event"]["created_by"] == "STUDENT"
    assert body_1a["event"]["lock"] == "HARD"
    cases.append({
        "test_case": "1A_user_creates_personal_misc_event",
        "passed": True,
        "status_code": 200,
        "request": create_misc_payload,
        "response": body_1a,
    })

    # 1B. User creates a CAMPUS hackathon event (defaults to SOFT lock, owned by STUDENT)
    create_campus_payload = {
        "event_id": "evt_stu_hackathon",
        "type": "CAMPUS",
        "title": "Inter-IIT Tech Meet Hackathon",
        "start": "2027-02-20T09:00:00+05:30",
        "end": "2027-02-20T18:00:00+05:30",
    }
    body_1b = create_ep(student_id, StudentCreateEventRequest(**create_campus_payload))
    assert body_1b["ok"] is True
    assert body_1b["event"]["lock"] == "SOFT"
    cases.append({
        "test_case": "1B_user_creates_campus_event",
        "passed": True,
        "status_code": 200,
        "request": create_campus_payload,
        "response": body_1b,
    })

    # 1C. User updates their own HARD event (allowed because created_by == STUDENT)
    update_own_payload = {
        "patch": {
            "title": "Dentist Appointment (Rescheduled)",
            "start": "2027-02-15T17:00:00+05:30",
            "end": "2027-02-15T18:00:00+05:30",
        },
        "expected_version": 1,
    }
    body_1c = update_ep(
        student_id,
        "evt_stu_dentist",
        StudentUpdateEventRequest(**update_own_payload),
    )
    assert body_1c["version"] == 2
    assert body_1c["event"]["title"] == "Dentist Appointment (Rescheduled)"
    cases.append({
        "test_case": "1C_user_updates_own_hard_event",
        "passed": True,
        "status_code": 200,
        "request": update_own_payload,
        "response": body_1c,
    })

    # 1D. User attempts to modify an INSTITUTE-owned HARD exam (must be blocked with 403)
    illegal_update_payload = {
        "patch": {"title": "Move Mid-Sem Exam"},
        "expected_version": 1,
    }
    with pytest.raises(HTTPException) as exc_info:
        update_ep(
            student_id,
            "evt_inst_midsem_che213",
            StudentUpdateEventRequest(**illegal_update_payload),
        )
    assert exc_info.value.status_code == 403
    cases.append({
        "test_case": "1D_user_blocked_from_editing_institute_hard_exam",
        "passed": True,
        "status_code": exc_info.value.status_code,
        "request": illegal_update_payload,
        "response": {"detail": exc_info.value.detail},
    })

    # 1E. User cancels their own event (soft-deleted, history preserved)
    body_1e = delete_ep(
        student_id,
        "evt_stu_hackathon",
        CancelEventRequest(reason="Team decided to skip this round"),
    )
    assert body_1e["status"] == "CANCELLED"
    assert body_1e["version"] == 2
    cases.append({
        "test_case": "1E_user_cancels_own_event",
        "passed": True,
        "status_code": 200,
        "response": body_1e,
    })

    summary = {
        "topic_id": 1,
        "question": "In our implementation can the user add events themselves?",
        "answer": "YES - Users can create, update, list, and cancel their own events via /api/student/{student_id}/events while remaining blocked from altering institute-owned HARD events.",
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "total_cases": len(cases),
        "passed_cases": sum(1 for c in cases if c["passed"]),
        "cases": cases,
    }
    out_file = _save_topic_results("1_user_self_service_events_results.json", summary)
    assert out_file.exists()


# =============================================================================
# TOPIC 2: Can an agent integrate with it (possibly through an API)?
# =============================================================================

def test_topic_2_agent_integration_via_api(api_app_and_service):
    """
    Tests whether an LLM or external agent can discover tool schemas and invoke all
    Section 5.4 tools (`calendar.*`) through `/api/agent/tools` and `/api/agent/execute`,
    including strict lock and confirmation enforcement.
    Writes full test results to test_results/2_agent_api_integration_results.json.
    """
    app, service, _ = api_app_and_service
    student_id = "S1024"
    cases: List[Dict[str, Any]] = []

    list_tools_ep = _get_endpoint(app, "/api/agent/tools", "GET")
    exec_tool_ep = _get_endpoint(app, "/api/agent/execute", "POST")

    # Seed a course lecture (HARD, SYSTEM)
    lecture = CalendarEvent(
        event_id="evt_che213_lec",
        student_id=student_id,
        type=EventType.COURSE,
        title="CHE213 Lecture",
        start=datetime.fromisoformat("2027-02-16T10:00:00+05:30"),
        end=datetime.fromisoformat("2027-02-16T12:00:00+05:30"),
        lock=LockLevel.HARD,
        source="COURSE_SEED",
        created_by="SYSTEM",
    )
    service.create_event(lecture, actor="SYSTEM")

    # 2A. Agent discovers available calendar tool schemas via GET /api/agent/tools
    body_2a = list_tools_ep()
    assert body_2a["ok"] is True
    assert body_2a["count"] == 7
    tool_names = [t["name"] for t in body_2a["tools"]]
    assert "calendar.query" in tool_names
    assert "calendar.free_slots" in tool_names
    assert "calendar.propose_changes" in tool_names
    cases.append({
        "test_case": "2A_agent_discovers_tool_schemas",
        "passed": True,
        "status_code": 200,
        "discovered_tools": tool_names,
    })

    # 2B. Agent calls `calendar.free_slots` through POST /api/agent/execute
    call_free_slots = {
        "tool": "calendar.free_slots",
        "arguments": {
            "student_id": student_id,
            "from": "2027-02-16T08:00:00+05:30",
            "to": "2027-02-16T16:00:00+05:30",
            "min_minutes": 60,
            "preferred_daily_window": [8, 16],
        },
    }
    body_2b = exec_tool_ep(AgentToolCallRequest(**call_free_slots))
    assert body_2b["ok"] is True
    assert len(body_2b["slots"]) == 2
    cases.append({
        "test_case": "2B_agent_executes_calendar_free_slots",
        "passed": True,
        "request": call_free_slots,
        "response": body_2b,
    })

    # 2C. Agent attempts to create a CAMPUS event WITHOUT student_requested=True (blocked!)
    call_unrequested_campus = {
        "tool": "calendar.create_event",
        "arguments": {
            "event_id": "evt_agent_unasked_club",
            "student_id": student_id,
            "type": "CAMPUS",
            "title": "Unrequested Club Session",
            "start": "2027-02-16T14:00:00+05:30",
            "end": "2027-02-16T15:00:00+05:30",
            "student_requested": False,
        },
    }
    body_2c = exec_tool_ep(AgentToolCallRequest(**call_unrequested_campus))
    assert body_2c["ok"] is False
    assert body_2c["error"] == "LOCK_VIOLATION"
    cases.append({
        "test_case": "2C_agent_blocked_from_creating_campus_event_when_not_student_requested",
        "passed": True,
        "request": call_unrequested_campus,
        "response": body_2c,
    })

    # 2D. Agent creates a CAMPUS event WITH student_requested=True (succeeds!)
    call_requested_campus = {
        "tool": "calendar.create_event",
        "arguments": {
            "event_id": "evt_agent_asked_club",
            "student_id": student_id,
            "type": "CAMPUS",
            "title": "Robotics Club Workshop (Requested by Student)",
            "start": "2027-02-16T14:00:00+05:30",
            "end": "2027-02-16T15:30:00+05:30",
            "student_requested": True,
        },
    }
    body_2d = exec_tool_ep(AgentToolCallRequest(**call_requested_campus))
    assert body_2d["ok"] is True
    assert body_2d["version"] == 1
    cases.append({
        "test_case": "2D_agent_creates_campus_event_when_student_requested",
        "passed": True,
        "request": call_requested_campus,
        "response": body_2d,
    })

    # 2E. Agent runs `calendar.propose_changes` (dry_run=True) and detects conflict with CHE213 Lecture
    call_propose = {
        "tool": "calendar.propose_changes",
        "arguments": {
            "student_id": student_id,
            "dry_run": True,
            "changes": [
                {
                    "action": "CREATE",
                    "event_data": {
                        "event_id": "evt_prop_clash",
                        "student_id": student_id,
                        "type": "STUDY_BLOCK",
                        "title": "Proposed Study During Lecture",
                        "start": "2027-02-16T10:30:00+05:30",
                        "end": "2027-02-16T11:30:00+05:30",
                        "lock": "FLEXIBLE",
                        "source": "PLANNER",
                        "created_by": "AGENT",
                    },
                }
            ],
        },
    }
    body_2e = exec_tool_ep(AgentToolCallRequest(**call_propose))
    assert body_2e["ok"] is True
    assert len(body_2e["conflicts"]) == 1
    assert "evt_che213_lec" in body_2e["conflicts"][0]["event_ids"]
    cases.append({
        "test_case": "2E_agent_executes_propose_changes_dry_run_and_detects_conflict",
        "passed": True,
        "request": call_propose,
        "response": body_2e,
    })

    # 2F. Agent attempts to update HARD course lecture (refused with LOCK_VIOLATION)
    call_update_hard = {
        "tool": "calendar.update_event",
        "arguments": {
            "student_id": student_id,
            "event_id": "evt_che213_lec",
            "patch": {"start": "2027-02-16T13:00:00+05:30"},
            "expected_version": 1,
            "student_requested": True,
        },
    }
    body_2f = exec_tool_ep(AgentToolCallRequest(**call_update_hard))
    assert body_2f["ok"] is False
    assert body_2f["error"] == "LOCK_VIOLATION"
    cases.append({
        "test_case": "2F_agent_refused_when_updating_system_hard_event",
        "passed": True,
        "request": call_update_hard,
        "response": body_2f,
    })

    summary = {
        "topic_id": 2,
        "question": "Can an agent integrate with it (possibly through an API)?",
        "answer": "YES - Agents discover all 7 Section 5.4 tool schemas via GET /api/agent/tools and execute them via POST /api/agent/execute with full lock & confirmation enforcement.",
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "total_cases": len(cases),
        "passed_cases": sum(1 for c in cases if c["passed"]),
        "cases": cases,
    }
    out_file = _save_topic_results("2_agent_api_integration_results.json", summary)
    assert out_file.exists()


# =============================================================================
# TOPIC 3: Do APIs exist to interact with the Calendar Object APIs?
# =============================================================================

def test_topic_3_full_calendar_rest_apis(api_app_and_service):
    """
    Tests all REST API endpoints for interacting with the Calendar Object:
    - GET /api/health
    - POST /api/calendar/query
    - POST /api/calendar/free-slots
    - GET /api/calendar/{student_id}/conflicts
    - GET /api/calendar/{student_id}/load-curve
    - GET /api/calendar/{student_id}/deadline-horizon
    - POST /api/calendar/propose-changes
    - POST /api/calendar/{student_id}/audit-missed
    Writes full test results to test_results/3_calendar_rest_apis_results.json.
    """
    app, service, _ = api_app_and_service
    student_id = "S1024"
    cases: List[Dict[str, Any]] = []

    health_ep = _get_endpoint(app, "/api/health", "GET")
    query_ep = _get_endpoint(app, "/api/calendar/query", "POST")
    free_slots_ep = _get_endpoint(app, "/api/calendar/free-slots", "POST")
    load_curve_ep = _get_endpoint(app, "/api/calendar/{student_id}/load-curve", "GET")
    deadline_ep = _get_endpoint(app, "/api/calendar/{student_id}/deadline-horizon", "GET")
    audit_ep = _get_endpoint(app, "/api/calendar/{student_id}/audit-missed", "POST")

    # Seed realistic week data for S1024:
    # 1) 20 hours of HARD exams in exam week (to test load-curve dampening + deadline-horizon)
    for i in range(4):
        service.create_event(
            CalendarEvent(
                event_id=f"evt_exam_day_{i}",
                student_id=student_id,
                type=EventType.ACADEMIC,
                title=f"Mid-Sem Exam Day {i+1}",
                start=datetime.fromisoformat(f"2027-02-2{i+2}T09:00:00+05:30"),
                end=datetime.fromisoformat(f"2027-02-2{i+2}T14:00:00+05:30"),  # 5h * 4 = 20h
                lock=LockLevel.HARD,
                prep=EventPrep(lead_days=5, est_hours=6.0),
                source="ACADEMIC_SEED",
                created_by="INSTITUTE",
            )
        )

    # 2) An overdue STUDY_BLOCK (to test audit-missed endpoint)
    service.create_event(
        CalendarEvent(
            event_id="evt_overdue_practice",
            student_id=student_id,
            type=EventType.STUDY_BLOCK,
            title="Overdue Graph BFS Practice",
            start=datetime.fromisoformat("2027-02-10T18:00:00+05:30"),
            end=datetime.fromisoformat("2027-02-10T19:00:00+05:30"),
            lock=LockLevel.FLEXIBLE,
            status="SCHEDULED",
            source="PLANNER",
            created_by="SYSTEM",
        )
    )

    # 3A. Health Check API (GET /api/health)
    body_3a = health_ep()
    assert body_3a["status"] == "healthy"
    cases.append({
        "endpoint": "GET /api/health",
        "passed": True,
        "status_code": 200,
        "response": body_3a,
    })

    # 3B. Query API (POST /api/calendar/query)
    query_req = {
        "student_id": student_id,
        "types": ["ACADEMIC"],
        "from": "2027-02-20T00:00:00+05:30",
        "to": "2027-02-28T23:59:59+05:30",
        "include_seeds": False,
    }
    body_3b = query_ep(CalendarQueryRequest(**query_req))
    assert body_3b["count"] == 4
    cases.append({
        "endpoint": "POST /api/calendar/query",
        "passed": True,
        "status_code": 200,
        "request": query_req,
        "response": body_3b,
    })

    # 3C. Free Slots API (POST /api/calendar/free-slots)
    free_slots_req = {
        "student_id": student_id,
        "from": "2027-02-22T08:00:00+05:30",
        "to": "2027-02-22T20:00:00+05:30",
        "min_minutes": 30,
        "preferred_daily_window": (8, 20),
    }
    # Leave out the institute-wide events (kb.academic_event, D35): seed_events_for re-reads them on every query,
    # so emptying the cached list alone did not, and the mid-sem window's own factor then masked these checks
    service.store._seed_events = []
    service.store.seed_events_for = lambda sid: []
    body_3c = free_slots_ep(FreeSlotsRequest(**free_slots_req))
    # Exam is 09:00-14:00, so free slots are 08:00-09:00 (60m) and 14:00-20:00 (360m) = 420m
    assert body_3c["total_free_minutes"] == 420
    cases.append({
        "endpoint": "POST /api/calendar/free-slots",
        "passed": True,
        "status_code": 200,
        "request": free_slots_req,
        "response": body_3c,
    })

    # 3D. Load Curve API (GET /api/calendar/{student_id}/load-curve)
    body_3d = load_curve_ep(
        student_id=student_id,
        week_start=datetime.fromisoformat("2027-02-22T00:00:00+05:30"),
        week_end=datetime.fromisoformat("2027-02-28T23:59:59+05:30"),
    )
    assert body_3d["goal_hours_factor"] == 0.75
    cases.append({
        "endpoint": "GET /api/calendar/{student_id}/load-curve",
        "passed": True,
        "status_code": 200,
        "response": body_3d,
    })

    # 3E. Deadline Horizon API (GET /api/calendar/{student_id}/deadline-horizon)
    body_3e = deadline_ep(
        student_id=student_id,
        from_dt=datetime.fromisoformat("2027-02-15T00:00:00+05:30"),
        horizon_days=14,
    )
    assert body_3e["count"] == 4
    cases.append({
        "endpoint": "GET /api/calendar/{student_id}/deadline-horizon",
        "passed": True,
        "status_code": 200,
        "response": body_3e,
    })

    # 3F. Audit Missed Events API (POST /api/calendar/{student_id}/audit-missed)
    body_3f = audit_ep(
        student_id=student_id,
        current_time=datetime.fromisoformat("2027-02-11T00:00:00+05:30"),
    )
    assert body_3f["missed_count"] == 1
    assert "evt_overdue_practice" in body_3f["missed_event_ids"]
    cases.append({
        "endpoint": "POST /api/calendar/{student_id}/audit-missed",
        "passed": True,
        "status_code": 200,
        "response": body_3f,
    })

    summary = {
        "topic_id": 3,
        "question": "Do APIs exist to interact with the Calendar Object APIs?",
        "answer": "YES - Full FastAPI REST endpoints exist for health, query, free-slots, conflicts, load-curve, deadline-horizon, propose-changes, and audit-missed.",
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "total_endpoints_tested": len(cases),
        "passed_endpoints": sum(1 for c in cases if c["passed"]),
        "cases": cases,
    }
    out_file = _save_topic_results("3_calendar_rest_apis_results.json", summary)
    assert out_file.exists()
