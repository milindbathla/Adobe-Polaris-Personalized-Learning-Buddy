"""
Test Suite for the Dedicated Calendar Agent (`CalendarAgent`).
Verifies:
1. All external components (PLANNER, ASSESSMENT_ENGINE, custom roles) interact with the Calendar
   exclusively through the Dedicated Calendar Agent (`/api/calendar-agent/ask`).
2. Dynamic, non-hardcoded caller roles (`CallerPolicyRegistry`) support arbitrary caller names and runtime policy updates.
3. Direct user editing (`USER_DIRECT_EDIT` and `/api/student/{student_id}/events`) allows full user control and pins edited study blocks.
4. Planner `SYNC_STUDY_PLAN` preserves user-pinned blocks while replacing flexible planner blocks.
5. Optional LLM mode (`use_llm=True`) works with both custom `llm_callable` and NL fallback while enforcing `LockManager` guardrails.
Writes detailed results to `calander object/test_results/4_dedicated_calendar_agent_results.json`.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest

current_dir = Path(__file__).resolve().parent
calander_obj_dir = current_dir.parent
if str(calander_obj_dir) not in sys.path:
    sys.path.insert(0, str(calander_obj_dir))

from src.api import StudentUpdateEventRequest, create_app
from src.calendar_agent import (
    AgentRequest,
    CalendarAgent,
    CallerPolicy,
    LLMCalendarAdapter,
)
from src.event_bus import EventBus
from src.json_store import JSONCalendarStore, atomic_write_json
from src.models import CalendarEvent, EventPrep, EventType, LockLevel
from src.service import CalendarService

RESULTS_DIR = calander_obj_dir / "test_results"


def _get_endpoint(app, path: str, method: str):
    for route in app.routes:
        if getattr(route, "path", None) == path and method.upper() in getattr(route, "methods", set()):
            return route.endpoint
    raise KeyError(f"Route {method} {path} not found")


@pytest.fixture
def dedicated_agent_env(tmp_path):
    store = JSONCalendarStore(base_data_dir=tmp_path)
    bus = EventBus()
    service = CalendarService(store=store, event_bus=bus)

    # Seed an institute HARD exam with prep window
    quiz_ev = CalendarEvent(
        event_id="evt_course_che211_q2",
        student_id="S1024",
        type=EventType.COURSE,
        subtype="QUIZ",
        title="CHE211 Quiz 2",
        start=datetime(2027, 2, 18, 10, 0, tzinfo=timezone.utc),
        end=datetime(2027, 2, 18, 11, 0, tzinfo=timezone.utc),
        lock=LockLevel.HARD,
        prep=EventPrep(lead_days=3, est_hours=3.0),
        source="INSTITUTE",
        created_by="SYSTEM",
    )
    service.create_event(quiz_ev, actor="SYSTEM")

    agent = CalendarAgent(service=service)
    app = create_app(service=service, agent=agent)
    return app, service, agent


def test_dedicated_calendar_agent_full_workflow(dedicated_agent_env):
    """
    End-to-end verification of the Dedicated Calendar Agent across:
    - Planning Context Broker (`GET_PLANNING_CONTEXT`)
    - Direct User Edit & Pinning (`USER_DIRECT_EDIT` + direct student PATCH)
    - Planner Study Plan Sync (`SYNC_STUDY_PLAN`) respecting pinned blocks
    - Dynamic Caller Role registration & wildcard resolution
    - LLM Mode (`use_llm=True`) via both injected LLM callable and NL router
    """
    app, service, agent = dedicated_agent_env
    ask_ep = _get_endpoint(app, "/api/calendar-agent/ask", "POST")
    user_edit_ep = _get_endpoint(app, "/api/calendar-agent/user-edit/{student_id}", "POST")
    stu_patch_ep = _get_endpoint(app, "/api/student/{student_id}/events/{event_id}", "PATCH")
    reg_policy_ep = _get_endpoint(app, "/api/calendar-agent/policies", "POST")
    audit_ep = _get_endpoint(app, "/api/calendar-agent/audit-log", "GET")

    sub_tests: List[Dict[str, Any]] = []

    # -------------------------------------------------------------------------
    # Sub-test 1: Planner asks Calendar Agent for 2-Week Planning Context
    # -------------------------------------------------------------------------
    ctx_resp = ask_ep(
        AgentRequest(
            caller="PLANNER",
            student_id="S1024",
            intent="GET_PLANNING_CONTEXT",
            payload={
                "from": "2027-02-15T08:00:00Z",
                "to": "2027-02-22T22:00:00Z",
                "min_minutes": 30,
                "horizon_days": 14,
            },
        )
    )
    assert ctx_resp["ok"] is True
    assert ctx_resp["intent"] == "GET_PLANNING_CONTEXT"
    assert ctx_resp["data"]["planning_free_minutes"] > 0
    assert len(ctx_resp["data"]["deadline_horizon"]) == 1
    assert ctx_resp["data"]["deadline_horizon"][0]["event_id"] == "evt_course_che211_q2"

    sub_tests.append(
        {
            "sub_test": "1. Planner requests 2-Week Planning Context via Dedicated Calendar Agent",
            "caller": "PLANNER",
            "endpoint": "POST /api/calendar-agent/ask (GET_PLANNING_CONTEXT)",
            "status": "PASSED",
            "planning_free_minutes": ctx_resp["data"]["planning_free_minutes"],
            "load_curve": ctx_resp["data"]["load_curve"],
            "deadlines_detected": len(ctx_resp["data"]["deadline_horizon"]),
        }
    )

    # -------------------------------------------------------------------------
    # Sub-test 2: Planner syncs initial 2-week STUDY_BLOCKs via Calendar Agent
    # -------------------------------------------------------------------------
    sync_resp_1 = ask_ep(
        AgentRequest(
            caller="PLANNER",
            student_id="S1024",
            intent="SYNC_STUDY_PLAN",
            payload={
                "window_start": "2027-02-15T08:00:00Z",
                "window_end": "2027-02-22T22:00:00Z",
                "study_blocks": [
                    {
                        "event_id": "evt_plan_block_1",
                        "title": "Video: Binary Trees",
                        "start": "2027-02-16T19:00:00Z",
                        "end": "2027-02-16T19:30:00Z",
                        "lock": "FLEXIBLE",
                    },
                    {
                        "event_id": "evt_plan_block_2",
                        "title": "Practice: Level Order Traversal",
                        "start": "2027-02-16T19:30:00Z",
                        "end": "2027-02-16T20:00:00Z",
                        "lock": "FLEXIBLE",
                    },
                ],
            },
        )
    )
    assert sync_resp_1["ok"] is True
    assert sync_resp_1["data"]["created_count"] == 2

    sub_tests.append(
        {
            "sub_test": "2. Planner syncs initial STUDY_BLOCK schedule via Calendar Agent",
            "caller": "PLANNER",
            "endpoint": "POST /api/calendar-agent/ask (SYNC_STUDY_PLAN)",
            "status": "PASSED",
            "sync_summary": sync_resp_1["data"],
        }
    )

    # -------------------------------------------------------------------------
    # Sub-test 3: Direct User Edit (Both via Student API and via Agent USER_DIRECT_EDIT)
    # -------------------------------------------------------------------------
    # 3A: User directly moves `evt_plan_block_1` via PATCH /api/student/S1024/events/evt_plan_block_1
    patched_by_user = stu_patch_ep(
        student_id="S1024",
        event_id="evt_plan_block_1",
        req=StudentUpdateEventRequest(
            patch={
                "start": "2027-02-16T20:30:00Z",
                "end": "2027-02-16T21:00:00Z",
                "title": "Video: Binary Trees (Moved by Student)",
            },
            expected_version=1,
        ),
    )
    assert patched_by_user["ok"] is True
    assert patched_by_user["pinned"] is True
    assert patched_by_user["event"]["lock"] == "SOFT"

    # 3B: User directly creates a personal event via POST /api/calendar-agent/user-edit/S1024
    user_created = user_edit_ep(
        student_id="S1024",
        body={
            "action": "CREATE",
            "event_data": {
                "event_id": "evt_stu_dentist",
                "type": "MISC",
                "title": "Dentist Appointment",
                "start": "2027-02-17T14:00:00Z",
                "end": "2027-02-17T15:30:00Z",
                "lock": "HARD",
            },
        },
    )
    assert user_created["ok"] is True
    assert user_created["data"]["event"]["lock"] == "HARD"

    sub_tests.append(
        {
            "sub_test": "3. Direct User Edit (User reschedules study block -> auto-pinned, and adds HARD personal event)",
            "caller": "STUDENT",
            "endpoints": [
                "PATCH /api/student/S1024/events/evt_plan_block_1",
                "POST /api/calendar-agent/user-edit/S1024",
            ],
            "status": "PASSED",
            "pinned_study_block": patched_by_user["event"],
            "created_personal_event": user_created["data"]["event"],
        }
    )

    # -------------------------------------------------------------------------
    # Sub-test 4: Subsequent Planner Sync Preserves User-Pinned Block
    # -------------------------------------------------------------------------
    sync_resp_2 = ask_ep(
        AgentRequest(
            caller="PLANNER",
            student_id="S1024",
            intent="SYNC_STUDY_PLAN",
            payload={
                "window_start": "2027-02-15T08:00:00Z",
                "window_end": "2027-02-22T22:00:00Z",
                "study_blocks": [
                    {
                        "event_id": "evt_plan_block_3",
                        "title": "Quiz: DSA Checkpoint",
                        "start": "2027-02-17T19:00:00Z",
                        "end": "2027-02-17T19:30:00Z",
                        "lock": "FLEXIBLE",
                    }
                ],
            },
        )
    )
    assert sync_resp_2["ok"] is True
    # `evt_plan_block_1` was pinned by user so it MUST be preserved!
    assert "evt_plan_block_1" in sync_resp_2["data"]["preserved_pinned_ids"]
    # `evt_plan_block_2` was unpinned FLEXIBLE so it was cancelled and replaced by `evt_plan_block_3`
    assert "evt_plan_block_2" in sync_resp_2["data"]["cancelled_ids"]
    assert "evt_plan_block_3" in sync_resp_2["data"]["created_ids"]

    sub_tests.append(
        {
            "sub_test": "4. Planner re-syncs schedule: user-pinned block is preserved while flexible block is replaced",
            "caller": "PLANNER",
            "endpoint": "POST /api/calendar-agent/ask (SYNC_STUDY_PLAN)",
            "status": "PASSED",
            "sync_diff": sync_resp_2["data"],
        }
    )

    # -------------------------------------------------------------------------
    # Sub-test 5: Dynamic Non-Hardcoded Caller Roles (Wildcard + Runtime Registration)
    # -------------------------------------------------------------------------
    # 5A: Brand-new unseen caller role 'CAREER_COACH_BOT' works immediately via wildcard policy
    unseen_caller_resp = ask_ep(
        AgentRequest(
            caller="CAREER_COACH_BOT",
            student_id="S1024",
            intent="FREE_SLOTS",
            payload={
                "from": "2027-02-18T08:00:00Z",
                "to": "2027-02-18T22:00:00Z",
                "min_minutes": 30,
            },
        )
    )
    assert unseen_caller_resp["ok"] is True
    assert unseen_caller_resp["resolved_policy"] == "*"

    # 5B: Dynamically register a restricted policy for 'READ_ONLY_ANALYTICS' at runtime
    reg_policy_ep(
        CallerPolicy(
            role_pattern="READ_ONLY_ANALYTICS",
            description="Analytics component allowed only to read free slots and load curve.",
            allowed_intents=["FREE_SLOTS", "LOAD_CURVE"],
            can_read=True,
            can_write_flexible=False,
        )
    )
    blocked_intent_resp = ask_ep(
        AgentRequest(
            caller="READ_ONLY_ANALYTICS",
            student_id="S1024",
            intent="CREATE_EVENT",
            payload={
                "title": "Unauthorized Write Attempt",
                "start": "2027-02-19T10:00:00Z",
                "end": "2027-02-19T11:00:00Z",
            },
        )
    )
    assert blocked_intent_resp["ok"] is False
    assert blocked_intent_resp["error"] == "POLICY_FORBIDDEN"

    sub_tests.append(
        {
            "sub_test": "5. Dynamic Caller Roles: unseen role ('CAREER_COACH_BOT') works via wildcard '*', and runtime policy ('READ_ONLY_ANALYTICS') enforces intent scope",
            "callers_tested": ["CAREER_COACH_BOT", "READ_ONLY_ANALYTICS"],
            "status": "PASSED",
            "wildcard_caller_response_ok": unseen_caller_resp["ok"],
            "restricted_caller_blocked_error": blocked_intent_resp["error"],
        }
    )

    # -------------------------------------------------------------------------
    # Sub-test 6: Optional LLM Mode (`use_llm=True`) — NL Fallback + Custom LLM Callable
    # -------------------------------------------------------------------------
    # 6A: Built-in NL router when `use_llm=True`
    nl_resp = ask_ep(
        AgentRequest(
            caller="CONVERSATION_AGENT",
            student_id="S1024",
            intent="ASK_NL",
            use_llm=True,
            prompt="What free slots do I have between 2027-02-18T08:00:00Z and 2027-02-18T22:00:00Z?",
        )
    )
    assert nl_resp["ok"] is True
    assert nl_resp["intent"] == "FREE_SLOTS"
    assert nl_resp["execution_mode"] == "deterministic_nl_fallback"

    # 6B: Pluggable Custom LLM Callable (`llm_callable`)
    def mock_llm_brain(prompt: str, tools: List[Dict[str, Any]], context: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "intent": "DEADLINE_HORIZON",
            "payload": {"from": "2027-02-15T00:00:00Z", "horizon_days": 7},
            "reasoning": f"LLM brain selected DEADLINE_HORIZON for prompt: '{prompt}'",
        }

    agent.llm_adapter = LLMCalendarAdapter(llm_callable=mock_llm_brain)
    llm_callable_resp = ask_ep(
        AgentRequest(
            caller="ASSESSMENT_ENGINE",
            student_id="S1024",
            use_llm=True,
            prompt="Check what exams are coming up this week so we can schedule a diagnostic quiz.",
        )
    )
    assert llm_callable_resp["ok"] is True
    assert llm_callable_resp["intent"] == "DEADLINE_HORIZON"
    assert llm_callable_resp["execution_mode"] == "llm_callable"
    assert llm_callable_resp["data"]["count"] == 1

    sub_tests.append(
        {
            "sub_test": "6. LLM Option (`use_llm=True`): Tested both NL fallback router and pluggable `llm_callable` brain",
            "status": "PASSED",
            "nl_fallback_mode": nl_resp["execution_mode"],
            "llm_callable_mode": llm_callable_resp["execution_mode"],
            "llm_reasoning": llm_callable_resp["reasoning"],
        }
    )

    # Verify audit log recorded all interactions
    audit_data = audit_ep()
    assert audit_data["count"] >= 6

    report = {
        "topic": "4. Dedicated Calendar Agent Broker (Component Gateway, Dynamic Roles, Direct User Edit & LLM Option)",
        "overall_status": "PASSED",
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "total_sub_tests": len(sub_tests),
        "audit_log_entries": audit_data["count"],
        "sub_tests": sub_tests,
    }
    atomic_write_json(RESULTS_DIR / "4_dedicated_calendar_agent_results.json", report)


def test_gemini_api_key_with_calendar_agent(dedicated_agent_env):
    """
    Tests the Dedicated Calendar Agent configured with the provided Gemini API Key:
    1. Component adds an event via natural language (`use_llm=True`)
    2. Component queries free slots via natural language (`use_llm=True`)
    3. Planner queries 2-week planning context via natural language (`use_llm=True`)
    4. Custom component checks conflicts via natural language (`use_llm=True`)
    Saves full request/response traces to `calander object/test_results/5_gemini_llm_calendar_agent_results.json`.
    """
    app, service, agent = dedicated_agent_env
    import os
    gemini_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("CALENDAR_AGENT_LLM_KEY")
    agent.llm_adapter = LLMCalendarAdapter(api_key=gemini_key, model="gemini-2.5-flash")

    ask_ep = _get_endpoint(app, "/api/calendar-agent/ask", "POST")
    traces: List[Dict[str, Any]] = []

    # 1. Component adds an event via natural language
    req_add = AgentRequest(
        caller="ASSESSMENT_ENGINE",
        student_id="S1024",
        intent="ASK_NL",
        use_llm=True,
        prompt="Create a STUDY_BLOCK event titled 'DSA Graph Traversal Practice' from 2027-02-19T18:00:00Z to 2027-02-19T19:00:00Z",
        payload={"type": "STUDY_BLOCK", "title": "DSA Graph Traversal Practice"},
    )
    resp_add = ask_ep(req_add)
    assert resp_add["ok"] is True
    assert resp_add["intent"] == "CREATE_EVENT"
    traces.append({"scenario": "1. Component Adds Event via Gemini / NL Agent", "request": req_add.model_dump(mode="json"), "response": resp_add})

    # 2. Component queries free slots via natural language
    req_slots = AgentRequest(
        caller="CONVERSATION_AGENT",
        student_id="S1024",
        intent="ASK_NL",
        use_llm=True,
        prompt="Find my free slots between 2027-02-18T08:00:00Z and 2027-02-18T22:00:00Z",
    )
    resp_slots = ask_ep(req_slots)
    assert resp_slots["ok"] is True
    assert resp_slots["intent"] == "FREE_SLOTS"
    assert resp_slots["data"]["total_free_minutes"] > 0
    traces.append({"scenario": "2. Component Queries Free Slots via Gemini / NL Agent", "request": req_slots.model_dump(mode="json"), "response": resp_slots})

    # 3. Planner requests full 2-week planning context via natural language
    req_ctx = AgentRequest(
        caller="PLANNER",
        student_id="S1024",
        intent="ASK_NL",
        use_llm=True,
        prompt="Give me the planning context snapshot from 2027-02-15T08:00:00Z to 2027-02-22T22:00:00Z",
    )
    resp_ctx = ask_ep(req_ctx)
    assert resp_ctx["ok"] is True
    assert resp_ctx["intent"] == "GET_PLANNING_CONTEXT"
    assert "planning_free_slots" in resp_ctx["data"]
    traces.append({"scenario": "3. Planner Queries 2-Week Planning Context via Gemini / NL Agent", "request": req_ctx.model_dump(mode="json"), "response": resp_ctx})

    # 4. Custom dynamic component checks conflicts via natural language
    req_conf = AgentRequest(
        caller="GOAL_COACH_AGENT",
        student_id="S1024",
        intent="ASK_NL",
        use_llm=True,
        prompt="Check if there are any schedule conflicts between 2027-02-15T00:00:00Z and 2027-02-22T23:59:00Z",
    )
    resp_conf = ask_ep(req_conf)
    assert resp_conf["ok"] is True
    assert resp_conf["intent"] == "CHECK_CONFLICTS"
    traces.append({"scenario": "4. Custom Component Queries Conflicts via Gemini / NL Agent", "request": req_conf.model_dump(mode="json"), "response": resp_conf})

    # 5. Component adds an event on Feb 27 via Gemini
    req_feb27 = AgentRequest(
        caller="ASSESSMENT_ENGINE",
        student_id="S1024",
        intent="ASK_NL",
        use_llm=True,
        prompt="Create a STUDY_BLOCK titled 'System Design Mock Interview' on Feb 27 2027 from 2027-02-27T14:00:00Z to 2027-02-27T16:00:00Z",
        payload={"type": "STUDY_BLOCK", "title": "System Design Mock Interview"},
    )
    resp_feb27 = ask_ep(req_feb27)
    assert resp_feb27["ok"] is True
    assert resp_feb27["intent"] == "CREATE_EVENT"
    assert "2027-02-27" in resp_feb27["data"]["event"]["start"]
    traces.append({"scenario": "5. Component Adds Event on Feb 27 via Gemini / NL Agent", "request": req_feb27.model_dump(mode="json"), "response": resp_feb27})

    # 6. Component asks for plans on 2nd March via Gemini
    req_mar2 = AgentRequest(
        caller="CONVERSATION_AGENT",
        student_id="S1024",
        intent="ASK_NL",
        use_llm=True,
        prompt="What are my plans on 2nd March 2027?",
    )
    resp_mar2 = ask_ep(req_mar2)
    assert resp_mar2["ok"] is True
    assert resp_mar2["intent"] in ("QUERY_EVENTS", "GET_PLANNING_CONTEXT")
    traces.append({"scenario": "6. Component Asks for Plans on 2nd March via Gemini / NL Agent", "request": req_mar2.model_dump(mode="json"), "response": resp_mar2})

    gemini_report = {
        "topic": "5. Gemini LLM & Natural-Language Calendar Agent Integration Tests",
        "overall_status": "PASSED",
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "total_scenarios": len(traces),
        "traces": traces,
    }
    atomic_write_json(RESULTS_DIR / "5_gemini_llm_calendar_agent_results.json", gemini_report)


