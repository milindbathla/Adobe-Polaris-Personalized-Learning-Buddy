"""Calendar Object tools for the gateway.

The calendar lives in ``calander object/src`` (a folder name with a space, imported by its own
launcher as a bare ``src`` package). The gateway loads it as the package ``calendar_object`` so it
cannot collide with ``recommendation_system.src``, then exposes:

  * the calendar's own 7 Section 5.4 tools (``calendar.query`` ... ``calendar.propose_changes``), served
    through its AgentToolRouter with its schemas, lock rules and optimistic locking unchanged;
  * the remaining service views (load curve, deadline horizon, missed-event audit, bi-temporal history);
  * the Dedicated Calendar Agent broker (capabilities, planning context, study-plan sync, user edits,
    generic ask, caller policies (read-only), audit log). Caller roles are enforced by the calendar's
    caller-policy registry; registering policies is deliberately NOT exposed here, so a calling agent
    cannot grant itself permissions.
"""
from __future__ import annotations

import importlib.util
import os
import sys
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any, Optional

from .registry import Tool, ToolError, ToolRegistry, obj

CAL_DIR = Path(__file__).resolve().parent.parent / "calander object"
PKG = "calendar_object"

S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}
DT = {"type": "string", "format": "date-time"}
SID = {"type": "string", "description": "student id, e.g. S1024"}
CALLER = {"type": "string", "description": "caller role checked against the calendar's caller policies "
                                           "(e.g. PLANNER, ASSESSMENT_ENGINE, CONVERSATION_AGENT)"}


def load_calendar_package() -> ModuleType:
    if PKG in sys.modules:
        return sys.modules[PKG]
    init = CAL_DIR / "src" / "__init__.py"
    if not init.exists():
        raise FileNotFoundError(f"calendar object not found at {init}")
    spec = importlib.util.spec_from_file_location(PKG, init, submodule_search_locations=[str(init.parent)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[PKG] = mod
    spec.loader.exec_module(mod)
    try:  # calendar stamps follow the orchestrator's injected clock (simulated time in runs, real time otherwise; U7)
        from orchestrator.contracts.schemas import clock_now
        importlib.import_module(f"{PKG}.clock").set_clock(clock_now)
    except Exception:  # noqa: BLE001  no orchestrator installed: the calendar keeps real time
        pass
    return mod


class CalendarBundle:
    """Service + tool router + dedicated agent sharing one JSON store."""

    def __init__(self, data_dir: Optional[str] = None, students_dir: Optional[str] = None):
        cal = load_calendar_package()
        self.cal = cal
        root = data_dir or os.getenv("CALENDAR_DATA_DIR")
        students = students_dir or os.getenv("CALENDAR_STUDENTS_DIR")
        store = cal.JSONCalendarStore(Path(root) if root else None, Path(students) if students else None)
        self.service = cal.CalendarService(store=store)
        self.service.store.load_institute_events()
        # student_id -> the tags of the student's goals, for calendar.exam_options; set by the gateway (D35)
        self.exam_goal_tags = None
        self.replan_listener = None  # set by the gateway when the calendar is shared (bridge.CalendarReplanListener)
        self.router = cal.AgentToolRouter(self.service)
        self.agent = cal.CalendarAgent(service=self.service)

    def now(self) -> datetime:
        """The calendar's own clock: the orchestrator's injected clock when the gateway bound it."""
        return importlib.import_module(f"{PKG}.clock").now()

    def ask(self, caller: str, student_id: str, intent: str, payload: dict[str, Any], prompt: Optional[str] = None,
            use_llm: bool = False, student_confirmed: bool = False) -> dict[str, Any]:
        req = self.cal.AgentRequest(caller=caller, student_id=student_id, intent=intent, payload=payload,
                                    prompt=prompt, use_llm=use_llm, student_confirmed=student_confirmed)
        resp = self.agent.handle_request(req).model_dump(mode="json")
        if not resp.get("ok"):
            raise ToolError(resp.get("error") or "CALENDAR_AGENT_ERROR",
                            resp.get("message") or resp.get("reasoning") or "calendar agent refused the request")
        return resp


def _dt(v: Optional[str], name: str) -> Optional[datetime]:
    if not v:
        return None
    try:
        return datetime.fromisoformat(v)
    except ValueError as e:
        raise ToolError("INVALID_ARGUMENTS", f"{name} must be ISO-8601, got {v!r}") from e


def register_calendar(reg: ToolRegistry, cb: CalendarBundle) -> None:
    tag = ["calendar"]
    svc = cb.service

    # 1. The calendar's own Section 5.4 tools, unchanged (its schemas, lock rules, error codes).
    mutating = {"calendar.create_event", "calendar.update_event", "calendar.cancel_event"}

    def via_router(name: str):
        def run(args: dict[str, Any]) -> dict[str, Any]:
            out = cb.router.execute_tool(name, args)
            if not out.get("ok"):
                raise ToolError(out.get("error") or "INVALID_REQUEST", out.get("message") or "calendar refused")
            return {k: v for k, v in out.items() if k not in ("ok", "tool")}
        return run

    for schema in cb.router.get_tool_schemas():
        reg.add(Tool(schema["name"], schema["description"], schema["parameters"], via_router(schema["name"]),
                     mutates=schema["name"] in mutating, tags=tag))

    # 2. Remaining service views.
    def update_prefs(a: dict[str, Any]) -> dict[str, Any]:
        try:
            p = svc.update_preferences(a["student_id"], dict(a.get("patch") or {}))
        except ValueError as e:
            raise ToolError("INVALID_REQUEST", str(e)) from e
        return {"student_id": a["student_id"], "preferences": p.model_dump(mode="json")}

    reg.add(Tool("calendar.update_preferences", "Update the student's calendar preferences used by free_slots and "
                 "planning_context: hours_per_week, preferred_daily_window [start_hour, end_hour], "
                 "min_session_minutes, max_session_minutes, blackout_event_types. Kept in sync automatically with "
                 "the recommender's study preferences when both run behind the gateway.",
                 obj({"student_id": SID, "patch": {"type": "object"}}, ["student_id", "patch"]), update_prefs,
                 mutates=True, tags=tag))
    reg.add(Tool("calendar.load_curve", "Weekly goal_hours_factor (0-1): how much goal study the week can take given "
                 "HARD exam load. The recommender multiplies its weekly budget by it.",
                 obj({"student_id": SID, "week_start": DT, "week_end": DT}, ["student_id", "week_start", "week_end"]),
                 lambda a: {"student_id": a["student_id"], "goal_hours_factor": svc.load_curve(
                     a["student_id"], _dt(a["week_start"], "week_start"), _dt(a["week_end"], "week_end"))}, tags=tag))
    reg.add(Tool("calendar.deadline_horizon", "Upcoming HARD events (exams, deadlines) within horizon_days, with "
                 "their preparation windows.",
                 obj({"student_id": SID, "from": DT, "horizon_days": I}, ["student_id", "from"]),
                 lambda a: {"deadlines": svc.deadline_horizon(a["student_id"], _dt(a["from"], "from"),
                                                              a.get("horizon_days", 14))}, tags=tag))
    # Competitive exams (D35): suggested from the student's goals, put on the calendar only when chosen.
    def exam_options(a: dict[str, Any]) -> dict[str, Any]:
        sid = a["student_id"]
        tags = cb.exam_goal_tags(sid) if cb.exam_goal_tags is not None and not a.get("all") else None
        return {"student_id": sid, "matched_on_goal_tags": sorted(tags) if tags is not None else None,
                "exams": svc.exam_options(sid, tags, _dt(a.get("now"), "now")),
                "institute_data": svc.store.institute.status()}

    def add_exam(a: dict[str, Any]) -> dict[str, Any]:
        try:
            ev = svc.add_exam(a["student_id"], a["exam_id"])
        except ValueError as e:
            raise ToolError("INVALID_REQUEST", str(e)) from e
        return {"student_id": a["student_id"], "event": ev.model_dump(mode="json")}

    reg.add(Tool("calendar.exam_options", "Competitive exams (GATE, GRE, ...) that fit the student's goals, from the "
                 "kb, with dates, registration window and prep lead time. Nothing is added to the calendar: offer "
                 "them and call calendar.add_exam for the one the student picks. all=true lists every exam.",
                 obj({"student_id": SID, "all": B, "now": DT}, ["student_id"]), exam_options, tags=tag))
    reg.add(Tool("calendar.add_exam", "Put a competitive exam the STUDENT chose on their calendar (HARD event with "
                 "its prep window). Idempotent. Only call it after the student picked the exam.",
                 obj({"student_id": SID, "exam_id": S}, ["student_id", "exam_id"]), add_exam, mutates=True,
                 tags=tag))
    reg.add(Tool("calendar.audit_missed", "Mark STUDY_BLOCK / ASSESSMENT events that ended without being DONE as "
                 "MISSED (emits event.missed). Returns the affected event ids.",
                 obj({"student_id": SID, "current_time": DT}, ["student_id"]),
                 lambda a: {"missed_event_ids": svc.check_missed_events(
                     a["student_id"], _dt(a.get("current_time"), "current_time"))}, mutates=True, tags=tag))

    def history(a: dict[str, Any]) -> dict[str, Any]:
        cal = svc.store.get_or_load_calendar(a["student_id"])
        out = {"student_id": cal.student_id, "file_version": cal.version, "last_updated": cal.last_updated.isoformat(),
               "active_count": len(cal.active_events), "history_count": len(cal.event_history),
               "active_events": [e.model_dump(mode="json") for e in cal.active_events]}
        if a.get("include_history", True):
            out["event_history"] = [e.model_dump(mode="json") for e in cal.event_history]
        return out
    reg.add(Tool("calendar.history", "Bi-temporal calendar file: active events and (optionally) every superseded "
                 "version.", obj({"student_id": SID, "include_history": B}, ["student_id"]), history, tags=tag))

    # 3. Dedicated Calendar Agent broker.
    reg.add(Tool("calendar.agent_capabilities", "Intents the Dedicated Calendar Agent supports and its caller "
                 "policies (who may do what).", obj({}), lambda a: cb.agent.get_capabilities(), tags=tag))
    reg.add(Tool("calendar.planning_context", "One-shot 2-week planning bundle for a planner: free slots, load "
                 "curve, deadline horizon, pinned study blocks, preferences and active events.",
                 obj({"student_id": SID, "caller": CALLER, "from": DT, "to": DT, "min_minutes": I,
                      "horizon_days": I}, ["student_id"]),
                 lambda a: cb.ask(a.get("caller", "PLANNER"), a["student_id"], "GET_PLANNING_CONTEXT",
                                  {"from": a.get("from"), "to": a.get("to"), "min_minutes": a.get("min_minutes", 30),
                                   "horizon_days": a.get("horizon_days", 14)}), tags=tag))
    reg.add(Tool("calendar.sync_study_plan", "Write a planner's STUDY_BLOCKs into the calendar while preserving "
                 "student-edited / pinned blocks and checking HARD conflicts. payload is the planner's block list "
                 "as the Calendar Agent expects it (see calendar.agent_capabilities).",
                 obj({"student_id": SID, "caller": CALLER, "payload": {"type": "object"}}, ["student_id", "payload"]),
                 lambda a: cb.ask(a.get("caller", "PLANNER"), a["student_id"], "SYNC_STUDY_PLAN", a["payload"]),
                 mutates=True, tags=tag))
    reg.add(Tool("calendar.user_edit", "Relay an explicit STUDENT action (CREATE, UPDATE, MOVE, LOCK, DONE, CANCEL) "
                 "with owner privileges. Only call this when the student themselves asked for the change. payload: "
                 "{action, event_id, patch, expected_version?}; MOVE / UPDATE put the new values in patch, e.g. "
                 "{\"action\": \"MOVE\", \"event_id\": \"evt_study_r_w07_001_v1\", \"patch\": {\"start\": "
                 "\"2027-02-20T10:00:00+05:30\", \"end\": \"2027-02-20T10:30:00+05:30\"}}; CREATE uses "
                 "{action, event_data: {type, title, start, end, lock?}}. A moved study block becomes pinned (the "
                 "planner keeps it).",
                 obj({"student_id": SID, "payload": {"type": "object"}}, ["student_id", "payload"]),
                 lambda a: cb.ask("STUDENT", a["student_id"], "USER_DIRECT_EDIT", a["payload"],
                                  student_confirmed=True), mutates=True, tags=tag))
    reg.add(Tool("calendar.agent_ask", "Generic Calendar Agent request: any supported intent with a payload, or "
                 "intent=ASK_NL with a natural-language prompt. Policy-checked against the caller role.",
                 obj({"student_id": SID, "caller": CALLER, "intent": S, "payload": {"type": "object"}, "prompt": S,
                      "use_llm": B}, ["student_id", "intent"]),
                 lambda a: cb.ask(a.get("caller", "COMPONENT"), a["student_id"], a["intent"], a.get("payload") or {},
                                  a.get("prompt"), bool(a.get("use_llm"))), mutates=True, tags=tag))
    reg.add(Tool("calendar.list_policies", "Registered caller policies and the wildcard default (read-only).", obj({}),
                 lambda a: {"default_policy": cb.agent.policy_registry.default_policy.model_dump(mode="json"),
                            "policies": {k: v.model_dump(mode="json")
                                         for k, v in cb.agent.policy_registry.policies.items()}}, tags=tag))
    reg.add(Tool("calendar.agent_audit_log", "Every request the Calendar Agent has handled in this server process.",
                 obj({"limit": I}), lambda a: {"interactions": cb.agent.audit_log[-max(1, a.get("limit", 200)):]},
                 tags=tag))
