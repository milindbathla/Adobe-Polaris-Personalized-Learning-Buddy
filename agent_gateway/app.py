"""Agent Gateway: one HTTP API over the assessment agent and the recommendation system.

    GET  /api/health
    GET  /api/agent/tools?format=generic|openai|anthropic|mcp&prefix=assessment.
    POST /api/agent/execute            {"tool": "...", "arguments": {...}}
    REST resources under /assessment/... and /recommendation/... (same handlers as the tools)

Auth: if AGENT_API_KEY is set, every request except /api/health needs
``Authorization: Bearer <key>`` or ``X-API-Key: <key>``. Callers identify themselves with
``X-Agent-Name`` (recorded in the audit log, AGENT_AUDIT_LOG).
"""
from __future__ import annotations

import hmac
import os
from typing import Any, Callable, Optional

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from assessment_agent.service import AssessmentService
from recommendation_system.src.service import RecommendationService

from . import localguard
from .bridge import (AssessmentMasterySource, AssessmentRecommendationBridge, CalendarObjectSource,
                     PlanCalendarBridge, register_calendar_replan_listener)
from .calendar_tools import CalendarBundle, register_calendar
from .registry import HTTP_STATUS, ToolRegistry
from .tools import register_assessment, register_bridge, register_plan_calendar_bridge, register_recommendation

VERSION = "1.0.0"


def build_registry(assessment: AssessmentService, recommendation: RecommendationService,
                   audit_path: Optional[str] = None, calendar: Optional[CalendarBundle] = None,
                   shared_calendar: Optional[bool] = None) -> ToolRegistry:
    """shared_calendar (default: env AGENT_SHARED_CALENDAR, else on): the Calendar Object becomes the
    recommender's only calendar; replans read it and committed plans are synced into it."""
    reg = ToolRegistry(audit_path)
    wb = None
    register_assessment(reg, assessment)
    register_recommendation(reg, recommendation)
    register_bridge(reg, AssessmentRecommendationBridge(assessment, recommendation))
    if os.getenv("AGENT_ENABLE_WORKBOOK", "1") != "0":  # notes, flashcards, study sessions, assignments (0026)
        from workbook.service import WorkbookService

        from .workbook_tools import register_practice, register_workbook
        wb = WorkbookService()
        register_workbook(reg, wb)
        register_practice(reg, wb, recommendation)
    if os.getenv("AGENT_ENABLE_KNOWLEDGE", "1") != "0":  # knowledge search for the chat agent's knowledge skill
        from .knowledge_tools import register_knowledge
        register_knowledge(reg, recommendation, wb)
    if os.getenv("AGENT_ENABLE_KB_ADMIN", "1") != "0":  # adding an institute course (D98); needs the Postgres store
        from .kb_tools import register_kb_admin
        register_kb_admin(reg, getattr(recommendation.store, "conninfo", None))
    # the assessment engine's BKT is the recommender's mastery for every tested skill (D36)
    recommendation.store.mastery_source = AssessmentMasterySource(assessment)
    if calendar is not None:
        register_calendar(reg, calendar)
        # an exam put on the calendar, from any caller, is a short-term goal: the exam's skills (its links, else its
        # course's, else those of the student's goals sharing its tags) due on the exam date, planned at prep hours
        def exam_added(ev: dict) -> None:
            if ev.get("action") != "CREATE" or not (ev.get("type") == "COMPETITIVE_EXAM" or ev.get("subtype") == "EXAM"):
                return
            e = calendar.service.store.get_active_event(ev["student_id"], ev["event_id"])
            recommendation.add_short_goal(
                e.student_id, f"exam_{e.event_id}", [{"skill_id": k} for k in e.links.skill_ids],
                e.start.date().isoformat(), course_code=e.links.course_code,
                tags=None if e.links.skill_ids or e.links.course_code else e.tags)
        calendar.service.event_bus.subscribe("calendar.changed", exam_added)
        bridge = PlanCalendarBridge(recommendation, calendar)
        register_plan_calendar_bridge(reg, bridge)
        if shared_calendar is None:
            shared_calendar = os.getenv("AGENT_SHARED_CALENDAR", "1") != "0"
        if shared_calendar:
            source = CalendarObjectSource(bridge)
            recommendation.store.calendar_source = source
            recommendation.preferences_sink = source.sync_preferences  # one set of study preferences
            # competitive exams are suggested from each student's goals; the student picks which to add (D35)
            calendar.exam_goal_tags = source.goal_tags
            register_calendar_replan_listener(recommendation, calendar)
    # topic quizzes and booked topic tests: the prerequisite rule in code (D132)
    from .quiz_tools import register_quiz
    register_quiz(reg, assessment, recommendation, calendar, wb)
    if calendar is not None:
        from .edit_tools import register_edits
        register_edits(reg, recommendation, calendar)
    return reg


def create_app(assessment: Optional[AssessmentService] = None,
               recommendation: Optional[RecommendationService] = None,
               api_key: Optional[str] = None, audit_path: Optional[str] = None,
               calendar: Optional[CalendarBundle] = None, enable_calendar: Optional[bool] = None) -> FastAPI:
    assessment = assessment or AssessmentService()
    recommendation = recommendation or RecommendationService(os.getenv("RECOMMENDATION_DATA_DIR"),
                                                             os.getenv("RECOMMENDATION_STUDENTS_DIR"))
    if enable_calendar is None:
        enable_calendar = os.getenv("AGENT_ENABLE_CALENDAR", "1") != "0"
    if calendar is None and enable_calendar:
        calendar = CalendarBundle()
    reg = build_registry(assessment, recommendation, audit_path, calendar)
    key = api_key if api_key is not None else os.getenv("AGENT_API_KEY", "")

    app = FastAPI(title="Learning Buddy Agent Gateway", version=VERSION,
                  description="Assessment agent + recommendation system as tools and REST for orchestrating agents.")
    # no origin by default: the website and the database viewer call from their servers, not from the browser
    origins = localguard.listed("AGENT_CORS_ORIGINS")
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])
    app.state.registry = reg

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if not key and (why := localguard.refusal(request.headers, origins)):
            return JSONResponse({"ok": False, "error": "FORBIDDEN", "message": why}, status_code=403)
        if key and request.url.path not in ("/api/health", "/docs", "/openapi.json"):
            got = request.headers.get("x-api-key") or ""
            authz = request.headers.get("authorization") or ""
            if authz.lower().startswith("bearer "):
                got = authz[7:]
            if not hmac.compare_digest(got.encode(), key.encode()):
                return JSONResponse({"ok": False, "error": "UNAUTHORIZED", "message": "missing or bad API key"},
                                    status_code=401)
        return await call_next(request)

    def caller(request: Request) -> str:
        return request.headers.get("x-agent-name") or "anonymous"

    def respond(env: dict[str, Any], ok_status: int = 200) -> JSONResponse:
        status = ok_status if env["ok"] else HTTP_STATUS.get(env.get("error", ""), 400)
        # Some component results carry datetimes / enums / pydantic models: make every envelope JSON-safe.
        return JSONResponse(jsonable_encoder(env), status_code=status)

    async def body(request: Request) -> dict[str, Any]:
        if request.method in ("GET", "DELETE"):
            return {}
        raw = await request.body()
        if not raw:
            return {}
        try:
            data = await request.json()
        except ValueError:
            return {"__invalid_json__": True}
        return data if isinstance(data, dict) else {"__invalid_json__": True}

    # ------------------------------------------------------------------ tool interface
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "healthy", "component": "AgentGateway", "version": VERSION, "tools": len(reg.tools),
                "components": sorted({t.name.split(".")[0] for t in reg.tools.values()}),
                "auth_required": bool(key)}

    @app.get("/api/agent/tools")
    def list_tools(format: str = "generic", prefix: Optional[str] = None) -> dict[str, Any]:
        tools = reg.schemas(format, prefix)
        return {"ok": True, "format": format, "count": len(tools), "tools": tools}

    @app.post("/api/agent/execute")
    async def execute(request: Request) -> JSONResponse:
        b = await body(request)
        if b.get("__invalid_json__") or not isinstance(b.get("tool"), str):
            return respond({"ok": False, "tool": None, "error": "INVALID_REQUEST",
                            "message": 'body must be {"tool": "<name>", "arguments": {...}}'})
        return respond(reg.execute(b["tool"], b.get("arguments") or {}, caller(request)))

    # ------------------------------------------------------------------ REST (thin: path/query/body -> tool args)
    def rest(method: str, path: str, tool: str, ok_status: int = 200,
             build: Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None) -> None:
        async def handler(request: Request) -> JSONResponse:
            b = await body(request)
            if b.get("__invalid_json__"):
                return respond({"ok": False, "tool": tool, "error": "INVALID_REQUEST", "message": "invalid JSON body"})
            props = reg.tools[tool].parameters.get("properties", {})
            q = {k: _coerce(v, (props.get(k) or {}).get("type")) for k, v in request.query_params.items()}
            args = build(dict(request.path_params), q, b) if build else {**q, **b, **request.path_params}
            return respond(reg.execute(tool, {k: v for k, v in args.items() if v is not None}, caller(request)),
                           ok_status)
        handler.__name__ = tool.replace(".", "_") + "_" + method.lower()
        app.add_api_route(path, handler, methods=[method], summary=reg.tools[tool].description.split(". ")[0],
                          tags=reg.tools[tool].tags)

    # assessment
    rest("GET", "/assessment/capabilities", "assessment.capabilities")
    rest("GET", "/assessment/courses/{course_code}", "assessment.get_course")
    rest("POST", "/assessment/topics/search", "assessment.search_topics")
    rest("PUT", "/assessment/students/{student_id}", "assessment.register_student",
         build=lambda p, q, b: {"student_id": p["student_id"], "profile": b.get("profile", b),
                                "overwrite": b.get("overwrite") if "profile" in b else q.get("overwrite")})
    rest("GET", "/assessment/students/{student_id}", "assessment.get_student")
    rest("GET", "/assessment/students/{student_id}/signals", "assessment.get_signals")
    rest("POST", "/assessment/students/{student_id}/external-evidence", "assessment.record_external_evidence")
    rest("POST", "/assessment/students/{student_id}/blueprints", "assessment.build_blueprint")
    rest("POST", "/assessment/students/{student_id}/generation-jobs", "assessment.generate_items", ok_status=202)
    rest("GET", "/assessment/jobs/{job_id}", "assessment.get_job")
    rest("GET", "/assessment/items", "assessment.list_items")
    rest("GET", "/assessment/items/{item_id}", "assessment.get_item")
    rest("POST", "/assessment/items/{item_id}/judge", "assessment.grade_open_answer")
    rest("POST", "/assessment/items/{item_id}/run", "assessment.run_samples")
    rest("POST", "/assessment/students/{student_id}/sessions", "assessment.start_session", ok_status=201)
    rest("GET", "/assessment/students/{student_id}/sessions/{session_id}", "assessment.get_session")
    rest("POST", "/assessment/students/{student_id}/sessions/{session_id}/next", "assessment.next_item")
    rest("POST", "/assessment/students/{student_id}/sessions/{session_id}/attempts", "assessment.submit_attempt")
    rest("POST", "/assessment/students/{student_id}/sessions/{session_id}/finish", "assessment.finish_session")
    # recommendation
    rest("GET", "/recommendation/catalogue/{what}", "recommendation.catalogue")
    rest("GET", "/recommendation/students", "recommendation.list_students")
    rest("POST", "/recommendation/students/{student_id}/replan", "recommendation.replan")
    rest("GET", "/recommendation/students/{student_id}/plan", "recommendation.get_plan")
    rest("GET", "/recommendation/students/{student_id}/plans", "recommendation.list_plans")
    rest("GET", "/recommendation/students/{student_id}/plan/items/{rec_id}", "recommendation.explain_item")
    rest("GET", "/recommendation/students/{student_id}/gaps", "recommendation.get_gaps")
    rest("GET", "/recommendation/students/{student_id}/skill-progress", "recommendation.get_skill_progress")
    rest("GET", "/recommendation/students/{student_id}/record", "recommendation.get_record")
    rest("GET", "/recommendation/students/{student_id}/skill-suggestions", "recommendation.skill_suggestions")
    rest("POST", "/recommendation/students/{student_id}/record", "recommendation.update_record")
    rest("POST", "/recommendation/students/{student_id}/skill-set/courses", "recommendation.confirm_courses")
    rest("POST", "/recommendation/students/{student_id}/goals/short", "recommendation.add_short_goal")
    rest("POST", "/recommendation/students/{student_id}/revert", "recommendation.revert_plan")
    rest("GET", "/recommendation/students/{student_id}/rating-topics", "recommendation.rating_topics")
    rest("POST", "/recommendation/students/{student_id}/rating-topics", "recommendation.rate_topics")
    rest("POST", "/recommendation/students/{student_id}/optional-skills", "recommendation.choose_optional_skills")
    rest("POST", "/recommendation/students/{student_id}/goal", "recommendation.switch_goal")
    rest("POST", "/recommendation/students/{student_id}/evidence", "recommendation.record_evidence")
    rest("PATCH", "/recommendation/students/{student_id}/preferences", "recommendation.update_preferences")
    rest("GET", "/recommendation/students/{student_id}/materials", "recommendation.list_materials")
    rest("POST", "/recommendation/students/{student_id}/materials/swap", "recommendation.swap_material")
    # workbook (notes, flashcards, study sessions, assignments and quizzes)
    if "workbook.list_notes" in reg.tools:
        W = "/workbook/students/{student_id}"
        for method, path, tool, st in (
                ("GET", "/folders", "list_folders", 200), ("POST", "/folders", "save_folder", 201),
                ("DELETE", "/folders/{folder_id}", "delete_folder", 200),
                ("POST", "/folders/order", "reorder_folders", 200),
                ("POST", "/files", "upload_file", 201), ("POST", "/summaries", "summarise_notes", 200),
                ("GET", "/notes", "list_notes", 200), ("POST", "/notes", "save_note", 201),
                ("GET", "/notes/{note_id}", "get_note", 200),
                ("GET", "/notes/{note_id}/original", "get_note_original", 200), ("PUT", "/notes/{note_id}", "save_note", 200),
                ("DELETE", "/notes/{note_id}", "delete_note", 200),
                ("POST", "/note-moves", "move_notes", 200),
                ("POST", "/note-quizzes", "create_note_quiz", 201),
                ("GET", "/note-quizzes/{assignment_id}", "get_note_quiz", 200),
                ("POST", "/note-quizzes/{assignment_id}/answers", "answer_note_quiz", 200),
                ("POST", "/notes/{note_id}/flashcards", "generate_cards", 201),
                ("GET", "/short-goals", "list_short_goals", 200), ("POST", "/short-goals", "save_short_goal", 201),
                ("POST", "/short-goals/{goal_id}/status", "set_short_goal_status", 200),
                ("POST", "/metrics", "record_metric", 201),
                ("GET", "/documents", "list_documents", 200), ("POST", "/documents", "upload_pdf", 201),
                ("GET", "/decks", "list_decks", 200), ("GET", "/cards", "list_cards", 200),
                ("POST", "/cards", "add_card", 201), ("DELETE", "/decks/{deck_id}/cards/{card_id}", "delete_card", 200),
                ("POST", "/decks/{deck_id}/cards/{card_id}/review", "review_card", 200),
                ("GET", "/study", "list_study", 200), ("GET", "/study/summary", "study_summary", 200),
                ("POST", "/study/start", "start_study", 200), ("POST", "/study/stop", "stop_study", 200),
                ("POST", "/study", "log_study", 201), ("DELETE", "/study/{session_id}", "delete_study", 200),
                ("GET", "/assignments", "list_assignments", 200), ("POST", "/assignments", "save_assignment", 201),
                ("PUT", "/assignments/{assignment_id}", "save_assignment", 200),
                ("POST", "/assignments/{assignment_id}/status", "update_assignment_status", 200),
                ("GET", "/assignments/{assignment_id}/history", "assignment_history", 200),
                ("DELETE", "/assignments/{assignment_id}", "delete_assignment", 200),
                ("GET", "/practice", "list_practice", 200), ("POST", "/practice", "start_practice", 201),
                ("GET", "/practice/{set_id}", "get_practice", 200),
                ("POST", "/practice/{set_id}/answer", "answer_practice", 200),
                ("POST", "/practice/{set_id}/finish", "finish_practice", 200),
                ("POST", "/capstone", "ensure_capstone", 200),
                ("POST", "/capstone/{assignment_id}/checkin", "checkin_capstone", 200)):
            rest(method, W + path, "workbook." + tool, ok_status=st)
    # bridge
    rest("POST", "/bridge/assessment-to-recommendation", "bridge.assessment_to_recommendation")
    if calendar is not None:
        rest("POST", "/bridge/plan-to-calendar", "bridge.plan_to_calendar")
        # calendar object (path/query/body -> the calendar's own tool arguments)
        rest("GET", "/calendar/students/{student_id}/events", "calendar.query")
        rest("GET", "/calendar/students/{student_id}/free-slots", "calendar.free_slots")
        rest("GET", "/calendar/students/{student_id}/conflicts", "calendar.conflicts")
        rest("GET", "/calendar/students/{student_id}/load-curve", "calendar.load_curve")
        rest("GET", "/calendar/students/{student_id}/deadlines", "calendar.deadline_horizon")
        rest("GET", "/calendar/students/{student_id}/history", "calendar.history")
        rest("GET", "/calendar/students/{student_id}/planning-context", "calendar.planning_context")
        rest("POST", "/calendar/students/{student_id}/events", "calendar.create_event", ok_status=201)
        rest("PATCH", "/calendar/students/{student_id}/events/{event_id}", "calendar.update_event")
        rest("POST", "/calendar/students/{student_id}/events/{event_id}/cancel", "calendar.cancel_event")
        rest("POST", "/calendar/students/{student_id}/propose-changes", "calendar.propose_changes")
        rest("POST", "/calendar/students/{student_id}/audit-missed", "calendar.audit_missed")
        rest("POST", "/calendar/students/{student_id}/sync-study-plan", "calendar.sync_study_plan")
        rest("POST", "/calendar/students/{student_id}/user-edit", "calendar.user_edit")
        rest("POST", "/calendar/students/{student_id}/ask", "calendar.agent_ask")
        rest("GET", "/calendar/agent/capabilities", "calendar.agent_capabilities")
        rest("GET", "/calendar/agent/policies", "calendar.list_policies")
        rest("GET", "/calendar/agent/audit-log", "calendar.agent_audit_log")
    return app


def _coerce(v: str, typ: Optional[str]) -> Any:
    """Query strings are text: convert only where the tool's schema says integer / boolean."""
    if typ == "boolean" and v.lower() in ("true", "false", "1", "0"):
        return v.lower() in ("true", "1")
    if typ == "integer" and v.lstrip("-").isdigit():
        return int(v)
    return v
