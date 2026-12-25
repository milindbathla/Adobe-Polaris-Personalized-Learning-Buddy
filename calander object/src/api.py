"""
REST API & Agent Tool Dispatcher for the Calendar Object.
Provides:
1. Student Self-Service APIs (create, update, cancel, view personal events)
2. Agent Tool Integration APIs (JSON tool schema discovery & tool execution router)
3. Full Calendar Object REST APIs (query, free_slots, conflicts, load_curve, deadline_horizon, propose_changes, audit)
"""

from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .calendar_agent import AgentRequest, CalendarAgent, CallerPolicy
from .json_store import ConcurrencyConflictError, EventNotFoundError
from .lock_manager import LockViolationError
from .models import (
    BusyStatus,
    CalendarEvent,
    EventImpact,
    EventLinks,
    EventPrep,
    EventStatus,
    EventType,
    LockLevel,
    ProposedChange,
)
from .service import CalendarService


# --- Request / Response Payloads ---

class StudentCreateEventRequest(BaseModel):
    event_id: Optional[str] = None
    type: EventType = EventType.MISC
    subtype: Optional[str] = None
    title: str
    start: datetime
    end: datetime
    all_day: bool = False
    rrule: Optional[str] = None
    busy: BusyStatus = BusyStatus.BUSY
    lock: Optional[LockLevel] = None
    links: EventLinks = Field(default_factory=EventLinks)
    prep: EventPrep = Field(default_factory=EventPrep)
    impact: EventImpact = Field(default_factory=EventImpact)


class StudentUpdateEventRequest(BaseModel):
    patch: Dict[str, Any]
    expected_version: int


class CancelEventRequest(BaseModel):
    reason: str = "Cancelled by user"


class CalendarQueryRequest(BaseModel):
    student_id: str
    from_dt: Optional[datetime] = Field(default=None, alias="from")
    to_dt: Optional[datetime] = Field(default=None, alias="to")
    types: Optional[List[EventType]] = None
    goal_id: Optional[str] = None
    course_code: Optional[str] = None
    status: Optional[EventStatus] = None
    include_seeds: bool = True

    model_config = {"populate_by_name": True}


class FreeSlotsRequest(BaseModel):
    student_id: str
    from_dt: datetime = Field(alias="from")
    to_dt: datetime = Field(alias="to")
    min_minutes: int = 30
    preferred_daily_window: Tuple[int, int] = (8, 22)

    model_config = {"populate_by_name": True}


class ProposeChangesRequest(BaseModel):
    student_id: str
    changes: List[ProposedChange]
    dry_run: bool = True


class AgentToolCallRequest(BaseModel):
    tool: str
    arguments: Dict[str, Any]


# --- Agent Tool Router (Section 5.4) ---

class AgentToolRouter:
    """
    Executes Section 5.4 agent tools (`calendar.*`) from JSON arguments and returns JSON dicts.
    Enforces lock rules and returns typed error payloads on LOCK_VIOLATION, OVERLAP, or VERSION_MISMATCH.
    """

    def __init__(self, service: CalendarService):
        self.service = service

    @staticmethod
    def get_tool_schemas() -> List[Dict[str, Any]]:
        """Returns tool definitions for LLM function-calling integration."""
        return [
            {
                "name": "calendar.query",
                "description": "Read-only query for calendar events matching time window and filters.",
                "parameters": {
                    "type": "object",
                    "required": ["student_id"],
                    "properties": {
                        "student_id": {"type": "string"},
                        "from": {"type": "string", "format": "date-time"},
                        "to": {"type": "string", "format": "date-time"},
                        "types": {"type": "array", "items": {"type": "string"}},
                        "goal_id": {"type": "string"},
                        "course_code": {"type": "string"},
                        "status": {"type": "string"},
                    },
                },
            },
            {
                "name": "calendar.free_slots",
                "description": "Read-only calculation of available study slots subtracting BUSY events.",
                "parameters": {
                    "type": "object",
                    "required": ["student_id", "from", "to"],
                    "properties": {
                        "student_id": {"type": "string"},
                        "from": {"type": "string", "format": "date-time"},
                        "to": {"type": "string", "format": "date-time"},
                        "min_minutes": {"type": "integer", "default": 30},
                        "preferred_daily_window": {
                            "type": "array",
                            "items": {"type": "integer"},
                            "default": [8, 22],
                        },
                    },
                },
            },
            {
                "name": "calendar.conflicts",
                "description": "Read-only check for overlapping BUSY calendar events.",
                "parameters": {
                    "type": "object",
                    "required": ["student_id"],
                    "properties": {
                        "student_id": {"type": "string"},
                        "from": {"type": "string", "format": "date-time"},
                        "to": {"type": "string", "format": "date-time"},
                    },
                },
            },
            {
                "name": "calendar.create_event",
                "description": ("Create a calendar event. Agents create MISC, CAMPUS or STUDY_BLOCK events, and "
                                "only when the student asked (student_requested=true); a student-requested "
                                "STUDY_BLOCK is pinned, so replans keep it. The orchestrator works out start and end "
                                "from the student's words before calling (lengths, parts of the day, their study "
                                "windows); this tool never parses text. rrule makes it weekly "
                                "(FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=YYYYMMDD)."),
                "parameters": {
                    "type": "object",
                    "required": ["student_id", "type", "title", "start", "end"],
                    "properties": {
                        "event_id": {"type": "string"},
                        "student_id": {"type": "string"},
                        "type": {"type": "string", "enum": [t.value for t in EventType]},
                        "subtype": {"type": "string"},
                        "title": {"type": "string"},
                        "start": {"type": "string", "format": "date-time"},
                        "end": {"type": "string", "format": "date-time"},
                        "lock": {"type": "string", "enum": [lk.value for lk in LockLevel]},
                        "student_requested": {"type": "boolean", "default": False},
                        "all_day": {"type": "boolean"},
                        "rrule": {"type": "string"},
                        "source": {"type": "string"},
                        "busy": {"type": "string"},
                        "impact": {"type": "object", "properties": {"goal_hours_factor": {"type": "number"}}},
                        "links": {"type": "object", "properties": {
                            "course_code": {"type": "string"}, "topic_ids": {"type": "array", "items": {"type": "string"}},
                            "skill_ids": {"type": "array", "items": {"type": "string"}},
                            "goal_ids": {"type": "array", "items": {"type": "string"}}}},
                    },
                },
            },
            {
                "name": "calendar.update_event",
                "description": "Update an existing event with optimistic locking and lock checks.",
                "parameters": {
                    "type": "object",
                    "required": ["student_id", "event_id", "patch", "expected_version"],
                    "properties": {
                        "student_id": {"type": "string"},
                        "event_id": {"type": "string"},
                        "patch": {"type": "object"},
                        "expected_version": {"type": "integer"},
                        "student_requested": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "calendar.cancel_event",
                "description": "Soft-delete an event (status=CANCELLED) while keeping version history.",
                "parameters": {
                    "type": "object",
                    "required": ["student_id", "event_id", "reason"],
                    "properties": {
                        "student_id": {"type": "string"},
                        "event_id": {"type": "string"},
                        "reason": {"type": "string"},
                        "student_requested": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "calendar.propose_changes",
                "description": "Simulate multi-event creates, updates, or cancels in memory (dry_run=True).",
                "parameters": {
                    "type": "object",
                    "required": ["student_id", "changes"],
                    "properties": {
                        "student_id": {"type": "string"},
                        "changes": {"type": "array", "items": {"type": "object"}},
                        "dry_run": {"type": "boolean", "default": True},
                    },
                },
            },
        ]

    def execute_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches an agent tool call and returns structured JSON output."""
        try:
            if tool_name == "calendar.query":
                from_dt = datetime.fromisoformat(arguments["from"]) if arguments.get("from") else None
                to_dt = datetime.fromisoformat(arguments["to"]) if arguments.get("to") else None
                types = [EventType(t) for t in arguments["types"]] if arguments.get("types") else None
                status = EventStatus(arguments["status"]) if arguments.get("status") else None
                events = self.service.query(
                    student_id=arguments["student_id"],
                    from_dt=from_dt,
                    to_dt=to_dt,
                    types=types,
                    goal_id=arguments.get("goal_id"),
                    course_code=arguments.get("course_code"),
                    status=status,
                    include_seeds=arguments.get("include_seeds", True),
                )
                return {
                    "ok": True,
                    "tool": tool_name,
                    "events": [e.model_dump(mode="json") for e in events],
                }

            elif tool_name == "calendar.free_slots":
                window = tuple(arguments.get("preferred_daily_window", [8, 22]))
                slots = self.service.free_slots(
                    student_id=arguments["student_id"],
                    from_dt=datetime.fromisoformat(arguments["from"]),
                    to_dt=datetime.fromisoformat(arguments["to"]),
                    min_minutes=arguments.get("min_minutes", 30),
                    preferred_daily_window=(window[0], window[1]),
                )
                return {
                    "ok": True,
                    "tool": tool_name,
                    "slots": [s.model_dump(mode="json") for s in slots],
                }

            elif tool_name == "calendar.conflicts":
                from_dt = datetime.fromisoformat(arguments["from"]) if arguments.get("from") else None
                to_dt = datetime.fromisoformat(arguments["to"]) if arguments.get("to") else None
                conflicts = self.service.conflicts(
                    student_id=arguments["student_id"],
                    from_dt=from_dt,
                    to_dt=to_dt,
                )
                return {
                    "ok": True,
                    "tool": tool_name,
                    "conflicts": [c.model_dump(mode="json") for c in conflicts],
                }

            elif tool_name == "calendar.create_event":
                ev_type = EventType(arguments["type"])
                student_requested = bool(arguments.get("student_requested", False))
                default_lock = (
                    LockLevel.HARD if ev_type == EventType.MISC
                    else LockLevel.SOFT if ev_type in (EventType.CAMPUS, EventType.GOAL_CHECKPOINT)
                    else LockLevel.FLEXIBLE
                )
                lock = LockLevel(arguments["lock"]) if arguments.get("lock") else default_lock
                ev = CalendarEvent(
                    event_id=arguments.get("event_id") or f"evt_{uuid.uuid4().hex[:8]}",
                    student_id=arguments["student_id"],
                    type=ev_type,
                    subtype=arguments.get("subtype"),
                    title=arguments["title"],
                    start=datetime.fromisoformat(arguments["start"]),
                    end=datetime.fromisoformat(arguments["end"]),
                    all_day=arguments.get("all_day", False),
                    rrule=arguments.get("rrule"),
                    busy=BusyStatus(arguments.get("busy", "BUSY")),
                    lock=lock,
                    source=arguments.get("source", "AGENT"),
                    created_by="STUDENT" if student_requested else "AGENT",
                    # a student-asked lighter week: the same goal-hours factor exam weeks carry
                    impact=EventImpact(**arguments["impact"]) if arguments.get("impact") else EventImpact(),
                    # what a student's own study block is for (course, topics, skills): the planner reads it
                    links=EventLinks(**arguments["links"]) if arguments.get("links") else EventLinks(),
                )
                created = self.service.create_event(
                    event=ev,
                    actor="AGENT",
                    is_student_confirmed=student_requested,
                )
                return {
                    "ok": True,
                    "tool": tool_name,
                    "event_id": created.event_id,
                    "version": created.version,
                    "event": created.model_dump(mode="json"),
                }

            elif tool_name == "calendar.update_event":
                student_requested = bool(arguments.get("student_requested", False))
                updated = self.service.update_event(
                    student_id=arguments["student_id"],
                    event_id=arguments["event_id"],
                    patch=arguments["patch"],
                    expected_version=int(arguments["expected_version"]),
                    actor="AGENT",
                    is_student_confirmed=student_requested,
                )
                return {
                    "ok": True,
                    "tool": tool_name,
                    "event_id": updated.event_id,
                    "version": updated.version,
                    "event": updated.model_dump(mode="json"),
                }

            elif tool_name == "calendar.cancel_event":
                student_requested = bool(arguments.get("student_requested", False))
                cancelled = self.service.cancel_event(
                    student_id=arguments["student_id"],
                    event_id=arguments["event_id"],
                    reason=arguments.get("reason", ""),
                    actor="AGENT",
                    is_student_confirmed=student_requested,
                )
                return {
                    "ok": True,
                    "tool": tool_name,
                    "event_id": cancelled.event_id,
                    "status": cancelled.status.value,
                    "version": cancelled.version,
                }

            elif tool_name == "calendar.propose_changes":
                changes = [ProposedChange.model_validate(c) for c in arguments["changes"]]
                result = self.service.propose_changes(
                    student_id=arguments["student_id"],
                    changes=changes,
                    dry_run=arguments.get("dry_run", True),
                )
                return {
                    "ok": True,
                    "tool": tool_name,
                    "diff": result.diff,
                    "conflicts": [c.model_dump(mode="json") for c in result.conflicts],
                    "needs_confirmation": result.needs_confirmation,
                }

            else:
                return {
                    "ok": False,
                    "tool": tool_name,
                    "error": "UNKNOWN_TOOL",
                    "message": f"Unknown calendar tool '{tool_name}'.",
                }

        except LockViolationError as e:
            return {
                "ok": False,
                "tool": tool_name,
                "error": "LOCK_VIOLATION",
                "message": str(e),
            }
        except ConcurrencyConflictError as e:
            return {
                "ok": False,
                "tool": tool_name,
                "error": "VERSION_MISMATCH",
                "message": str(e),
            }
        except (EventNotFoundError, ValueError) as e:
            return {
                "ok": False,
                "tool": tool_name,
                "error": "INVALID_REQUEST",
                "message": str(e),
            }


# --- FastAPI Application Factory ---

def create_app(
    service: Optional[CalendarService] = None,
    agent: Optional[CalendarAgent] = None,
) -> FastAPI:
    cal_service = service or CalendarService()
    cal_service.store.load_institute_events()
    tool_router = AgentToolRouter(cal_service)
    calendar_agent = agent or CalendarAgent(service=cal_service)

    app = FastAPI(
        title="Learning Buddy Calendar Object API",
        version="1.0.0",
        description="Pure-JSON Calendar Object API for student self-service, agent tools, and planner views.",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health_check() -> Dict[str, Any]:
        return {"status": "healthy", "component": "CalendarObject", "storage": "PureJSON"}

    # =========================================================================
    # 1. STUDENT SELF-SERVICE ENDPOINTS (User adds/edits/cancels their own events)
    # =========================================================================

    @app.post("/api/student/{student_id}/events")
    def student_create_event(student_id: str, req: StudentCreateEventRequest) -> Dict[str, Any]:
        """Allows a student to directly add their own events (MISC, CAMPUS, COURSE, etc.)."""
        default_lock = (
            LockLevel.HARD if req.type in (EventType.MISC, EventType.COURSE, EventType.ACADEMIC)
            else LockLevel.SOFT
        )
        ev = CalendarEvent(
            event_id=req.event_id or f"evt_stu_{uuid.uuid4().hex[:8]}",
            student_id=student_id,
            type=req.type,
            subtype=req.subtype,
            title=req.title,
            start=req.start,
            end=req.end,
            all_day=req.all_day,
            rrule=req.rrule,
            busy=req.busy,
            lock=req.lock or default_lock,
            links=req.links,
            prep=req.prep,
            impact=req.impact,
            source="STUDENT",
            created_by="STUDENT",
        )
        try:
            created = cal_service.create_event(ev, actor="STUDENT", is_student_confirmed=True)
            return {
                "ok": True,
                "event_id": created.event_id,
                "version": created.version,
                "event": created.model_dump(mode="json"),
            }
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.patch("/api/student/{student_id}/events/{event_id}")
    def student_update_event(
        student_id: str,
        event_id: str,
        req: StudentUpdateEventRequest,
    ) -> Dict[str, Any]:
        """Allows a student to update their own events (including student-owned HARD events and pinning STUDY_BLOCKs)."""
        try:
            active_ev = cal_service.store.get_active_event(student_id, event_id)
            patch = dict(req.patch)
            if active_ev and active_ev.type == EventType.STUDY_BLOCK:
                patch.setdefault("created_by", "STUDENT")
                if active_ev.lock == LockLevel.FLEXIBLE and "lock" not in patch:
                    patch["lock"] = LockLevel.SOFT
            updated = cal_service.update_event(
                student_id=student_id,
                event_id=event_id,
                patch=patch,
                expected_version=req.expected_version,
                actor="STUDENT",
                is_student_confirmed=True,
            )
            return {
                "ok": True,
                "event_id": updated.event_id,
                "version": updated.version,
                "pinned": calendar_agent._is_pinned_study_block(updated),
                "event": updated.model_dump(mode="json"),
            }
        except LockViolationError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except ConcurrencyConflictError as e:
            raise HTTPException(status_code=409, detail=str(e))
        except (EventNotFoundError, ValueError) as e:
            raise HTTPException(status_code=404, detail=str(e))

    @app.delete("/api/student/{student_id}/events/{event_id}")
    def student_cancel_event(
        student_id: str,
        event_id: str,
        req: Optional[CancelEventRequest] = None,
    ) -> Dict[str, Any]:
        """Allows a student to cancel their own events."""
        reason = req.reason if req else "Cancelled by student"
        try:
            cancelled = cal_service.cancel_event(
                student_id=student_id,
                event_id=event_id,
                reason=reason,
                actor="STUDENT",
                is_student_confirmed=True,
            )
            return {
                "ok": True,
                "event_id": cancelled.event_id,
                "status": cancelled.status.value,
                "version": cancelled.version,
            }
        except LockViolationError as e:
            raise HTTPException(status_code=403, detail=str(e))
        except (EventNotFoundError, ValueError) as e:
            raise HTTPException(status_code=404, detail=str(e))

    @app.get("/api/student/{student_id}/events")
    def student_list_events(
        student_id: str,
        from_dt: Optional[datetime] = Query(default=None, alias="from"),
        to_dt: Optional[datetime] = Query(default=None, alias="to"),
        include_seeds: bool = True,
    ) -> Dict[str, Any]:
        """Lists active events for a student."""
        events = cal_service.query(
            student_id=student_id,
            from_dt=from_dt,
            to_dt=to_dt,
            include_seeds=include_seeds,
        )
        return {
            "ok": True,
            "student_id": student_id,
            "count": len(events),
            "events": [e.model_dump(mode="json") for e in events],
        }

    # =========================================================================
    # 2. AGENT INTEGRATION ENDPOINTS (LLM Tool Discovery & Execution)
    # =========================================================================

    @app.get("/api/agent/tools")
    def agent_list_tools() -> Dict[str, Any]:
        """Returns the 7 Section 5.4 Calendar Agent Tool JSON schemas."""
        tools = tool_router.get_tool_schemas()
        return {"ok": True, "count": len(tools), "tools": tools}

    @app.post("/api/agent/execute")
    def agent_execute_tool(req: AgentToolCallRequest) -> Dict[str, Any]:
        """Executes a named calendar.* tool on behalf of the Conversation Agent."""
        return tool_router.execute_tool(req.tool, req.arguments)

    # =========================================================================
    # 2B. DEDICATED CALENDAR AGENT BROKER ENDPOINTS (All Components & User Gateway)
    # =========================================================================

    @app.get("/api/calendar-agent/capabilities")
    def calendar_agent_capabilities() -> Dict[str, Any]:
        """Returns supported intents and dynamic caller policies for the Dedicated Calendar Agent."""
        return {"ok": True, **calendar_agent.get_capabilities()}

    @app.post("/api/calendar-agent/ask")
    def calendar_agent_ask(req: AgentRequest) -> Dict[str, Any]:
        """
        Unified gateway where ANY component (with any dynamic caller role) or the user
        asks the Dedicated Calendar Agent for context or mutations (deterministic or LLM mode).
        """
        resp = calendar_agent.handle_request(req)
        return resp.model_dump(mode="json")

    @app.get("/api/calendar-agent/planning-context/{student_id}")
    def calendar_agent_planning_context(
        student_id: str,
        caller: str = "PLANNER",
        from_dt: Optional[datetime] = Query(default=None, alias="from"),
        to_dt: Optional[datetime] = Query(default=None, alias="to"),
        min_minutes: int = 30,
        horizon_days: int = 14,
    ) -> Dict[str, Any]:
        """One-shot planning context endpoint mediated by the Dedicated Calendar Agent."""
        req = AgentRequest(
            caller=caller,
            student_id=student_id,
            intent="GET_PLANNING_CONTEXT",
            payload={
                "from": from_dt.isoformat() if from_dt else None,
                "to": to_dt.isoformat() if to_dt else None,
                "min_minutes": min_minutes,
                "horizon_days": horizon_days,
            },
        )
        return calendar_agent.handle_request(req).model_dump(mode="json")

    @app.post("/api/calendar-agent/sync-study-plan/{student_id}")
    def calendar_agent_sync_study_plan(
        student_id: str,
        body: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Mediated endpoint for the Planner to sync 2-week STUDY_BLOCKs while preserving user-pinned edits."""
        caller = body.get("caller", "PLANNER")
        req = AgentRequest(
            caller=caller,
            student_id=student_id,
            intent="SYNC_STUDY_PLAN",
            payload=body,
        )
        return calendar_agent.handle_request(req).model_dump(mode="json")

    @app.post("/api/calendar-agent/user-edit/{student_id}")
    def calendar_agent_user_edit(
        student_id: str,
        body: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Direct user edit endpoint mediated by the Dedicated Calendar Agent (CREATE, UPDATE, MOVE, LOCK, DONE, CANCEL)."""
        req = AgentRequest(
            caller=body.get("caller", "STUDENT"),
            student_id=student_id,
            intent="USER_DIRECT_EDIT",
            payload=body,
            student_confirmed=True,
        )
        return calendar_agent.handle_request(req).model_dump(mode="json")

    @app.get("/api/calendar-agent/policies")
    def calendar_agent_list_policies() -> Dict[str, Any]:
        """Lists all currently registered caller policies and the wildcard default policy."""
        return {
            "ok": True,
            "default_policy": calendar_agent.policy_registry.default_policy.model_dump(mode="json"),
            "policies": {
                k: v.model_dump(mode="json")
                for k, v in calendar_agent.policy_registry.policies.items()
            },
        }

    @app.post("/api/calendar-agent/policies")
    def calendar_agent_register_policy(policy: CallerPolicy) -> Dict[str, Any]:
        """Dynamically registers or updates a caller role policy at runtime without code changes."""
        saved = calendar_agent.policy_registry.register_policy(policy)
        return {"ok": True, "policy": saved.model_dump(mode="json")}

    @app.get("/api/calendar-agent/audit-log")
    def calendar_agent_audit_log() -> Dict[str, Any]:
        """Returns the audit trail of all component and user requests handled by the Dedicated Calendar Agent."""
        return {
            "ok": True,
            "count": len(calendar_agent.audit_log),
            "interactions": calendar_agent.audit_log,
        }

    # =========================================================================
    # 3. GENERAL CALENDAR SERVICE & DERIVED VIEW REST ENDPOINTS
    # =========================================================================

    @app.post("/api/calendar/query")
    def api_calendar_query(req: CalendarQueryRequest) -> Dict[str, Any]:
        events = cal_service.query(
            student_id=req.student_id,
            from_dt=req.from_dt,
            to_dt=req.to_dt,
            types=req.types,
            goal_id=req.goal_id,
            course_code=req.course_code,
            status=req.status,
            include_seeds=req.include_seeds,
        )
        return {
            "ok": True,
            "count": len(events),
            "events": [e.model_dump(mode="json") for e in events],
        }

    @app.post("/api/calendar/free-slots")
    def api_calendar_free_slots(req: FreeSlotsRequest) -> Dict[str, Any]:
        slots = cal_service.free_slots(
            student_id=req.student_id,
            from_dt=req.from_dt,
            to_dt=req.to_dt,
            min_minutes=req.min_minutes,
            preferred_daily_window=req.preferred_daily_window,
        )
        return {
            "ok": True,
            "count": len(slots),
            "total_free_minutes": sum(s.minutes for s in slots),
            "slots": [s.model_dump(mode="json") for s in slots],
        }

    @app.get("/api/calendar/{student_id}/conflicts")
    def api_calendar_conflicts(
        student_id: str,
        from_dt: Optional[datetime] = Query(default=None, alias="from"),
        to_dt: Optional[datetime] = Query(default=None, alias="to"),
    ) -> Dict[str, Any]:
        conflicts = cal_service.conflicts(student_id=student_id, from_dt=from_dt, to_dt=to_dt)
        return {
            "ok": True,
            "count": len(conflicts),
            "conflicts": [c.model_dump(mode="json") for c in conflicts],
        }

    @app.get("/api/calendar/{student_id}/load-curve")
    def api_calendar_load_curve(
        student_id: str,
        week_start: datetime,
        week_end: datetime,
    ) -> Dict[str, Any]:
        factor = cal_service.load_curve(
            student_id=student_id,
            week_start=week_start,
            week_end=week_end,
        )
        return {
            "ok": True,
            "student_id": student_id,
            "week_start": week_start.isoformat(),
            "week_end": week_end.isoformat(),
            "goal_hours_factor": factor,
        }

    @app.get("/api/calendar/{student_id}/deadline-horizon")
    def api_calendar_deadline_horizon(
        student_id: str,
        from_dt: datetime,
        horizon_days: int = 14,
    ) -> Dict[str, Any]:
        deadlines = cal_service.deadline_horizon(
            student_id=student_id,
            from_dt=from_dt,
            horizon_days=horizon_days,
        )
        return {
            "ok": True,
            "student_id": student_id,
            "horizon_days": horizon_days,
            "count": len(deadlines),
            "deadlines": deadlines,
        }

    @app.post("/api/calendar/propose-changes")
    def api_calendar_propose_changes(req: ProposeChangesRequest) -> Dict[str, Any]:
        try:
            result = cal_service.propose_changes(
                student_id=req.student_id,
                changes=req.changes,
                dry_run=req.dry_run,
            )
            return {
                "ok": True,
                "diff": result.diff,
                "conflicts": [c.model_dump(mode="json") for c in result.conflicts],
                "needs_confirmation": result.needs_confirmation,
            }
        except LockViolationError as e:
            raise HTTPException(status_code=403, detail=str(e))

    @app.post("/api/calendar/{student_id}/audit-missed")
    def api_calendar_audit_missed(
        student_id: str,
        current_time: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        missed_ids = cal_service.check_missed_events(
            student_id=student_id,
            current_time=current_time,
        )
        return {
            "ok": True,
            "student_id": student_id,
            "missed_count": len(missed_ids),
            "missed_event_ids": missed_ids,
        }

    @app.get("/api/student/{student_id}/history")
    def api_student_calendar_history(student_id: str) -> Dict[str, Any]:
        """Returns the full bi-temporal StudentCalendarFile (active_events + event_history)."""
        cal = cal_service.store.get_or_load_calendar(student_id)
        return {
            "ok": True,
            "student_id": cal.student_id,
            "file_version": cal.version,
            "last_updated": cal.last_updated.isoformat(),
            "active_count": len(cal.active_events),
            "history_count": len(cal.event_history),
            "active_events": [e.model_dump(mode="json") for e in cal.active_events],
            "event_history": [e.model_dump(mode="json") for e in cal.event_history],
        }

    front_dir = Path(__file__).resolve().parent.parent / "front"
    if front_dir.exists():
        app.mount("/front", StaticFiles(directory=str(front_dir), html=True), name="front")

        @app.get("/")
        def serve_root_ui() -> FileResponse:
            return FileResponse(str(front_dir / "index.html"))

        @app.get("/styles.css")
        def serve_root_css() -> FileResponse:
            return FileResponse(str(front_dir / "styles.css"), media_type="text/css")

        @app.get("/app.js")
        def serve_root_js() -> FileResponse:
            return FileResponse(str(front_dir / "app.js"), media_type="application/javascript")

    return app

