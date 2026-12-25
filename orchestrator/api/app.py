"""Orchestrator HTTP API (API only). Chat lives in chat_agent (:8250, D122); this keeps memory, onboarding and jobs.

    GET  /api/students/{sid}/memory                   PanelView ("What the buddy knows")
    GET  /api/students/{sid}/memory/search?q=&k=5     mem0 facts for the chat agent
    POST /api/students/{sid}/memory/learn             {session_id, turn_id, text}: mem0 learns from a chat turn
    POST /api/students/{sid}/memory/action            MemoryAction + session_id
    GET  /api/students/{sid}/memory/export            everything above as one JSON file
    POST /api/students/{sid}/sessions/{ses}/close     close the session (writes the episode)
    POST /api/students/{sid}/nightly                  daily reflection, fulfilment, learner profile, D8 expiry
    POST /api/scheduler/tick                          fire due scheduled intents now
    GET  /api/students/{sid}/audit?limit=50           audit rows (admin replay)
    GET  /api/students/{sid}/events                   change events
    GET  /api/health
    /api/onboarding/...                               onboarding (onboarding/api.py; service key; ORCH_ONBOARDING=0 off)
        POST sessions | GET sessions/{id} | POST sessions/{id}/answers | POST sessions/{id}/uploads/{kind}?filename=
        POST sessions/{id}/edit/{qid} | GET sessions/{id}/report | POST sessions/{id}/pause | .../resume
        GET  similarity?q=&kinds=
The engines are reached in-process through the Agent Gateway's tool registry.

Authentication (``Authorization: Bearer <key>`` or ``X-API-Key: <key>``; /api/health and the docs stay open):
    ORCH_API_KEY        service key: full access (the app backend, admin tools, the scheduler tick)
    ORCH_STUDENT_KEYS   "S1024=key1,S2001=key2": a student key acts only for its own student id (path or body)
With neither set the API is open, for local development only; startup logs a warning.
"""
from __future__ import annotations

import hmac
import logging
import os
from datetime import datetime
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from agent_gateway import localguard
from orchestrator.kernel.orchestrator import Orchestrator
from orchestrator.api.panel import build_panel, export_all
from orchestrator.contracts.schemas import MemoryAction, TurnRequest

VERSION = "1.0.0"
log = logging.getLogger(__name__)
OPEN_PATHS = ("/api/health", "/docs", "/redoc", "/openapi.json")


class Auth:
    """Service key = any student; a student key = that student only. No keys configured = open (dev)."""

    def __init__(self, service_key: Optional[str] = None, student_keys: Optional[dict[str, str]] = None):
        self.service_key = service_key or ""
        self.student_keys = dict(student_keys or {})  # student_id -> key

    @classmethod
    def from_env(cls) -> "Auth":
        pairs = {}
        for part in (os.getenv("ORCH_STUDENT_KEYS") or "").split(","):
            if "=" in part:
                sid, key = part.split("=", 1)
                if sid.strip() and key.strip():
                    pairs[sid.strip()] = key.strip()
        return cls(os.getenv("ORCH_API_KEY", ""), pairs)

    @property
    def enabled(self) -> bool:
        return bool(self.service_key or self.student_keys)

    def identify(self, token: str) -> Optional[str]:
        """'*' for the service key, the student id for a student key, None for anything else."""
        if not token:
            return None
        if self.service_key and hmac.compare_digest(token, self.service_key):
            return "*"
        for sid, key in self.student_keys.items():
            if hmac.compare_digest(token, key):
                return sid
        return None


def _token(request: Request) -> str:
    h = request.headers.get("authorization", "")
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return request.headers.get("x-api-key", "").strip()


def _allow(request: Request, sid: Optional[str], service_only: bool = False) -> None:
    who = getattr(request.state, "principal", "*")
    if who == "*":
        return
    if service_only or sid is None or who != sid:
        raise HTTPException(403, "this key may only act for its own student" if not service_only else
                            "service key required")


def build_orchestrator(data_dir: Optional[str] = None, clock: Any = None, llm: Any = None,
                       registry: Any = None, recommendation: Any = None) -> Orchestrator:
    if registry is None or recommendation is None:
        from agent_gateway.app import build_registry
        from agent_gateway.calendar_tools import CalendarBundle
        from assessment_agent.service import AssessmentService
        from recommendation_system.src.service import RecommendationService

        recommendation = recommendation or RecommendationService(os.getenv("RECOMMENDATION_DATA_DIR"),
                                                                 os.getenv("RECOMMENDATION_STUDENTS_DIR"))
        cal = CalendarBundle() if os.getenv("AGENT_ENABLE_CALENDAR", "1") != "0" else None
        registry = build_registry(AssessmentService(), recommendation, os.getenv("AGENT_AUDIT_LOG"), cal)
    return Orchestrator(registry, recommendation, data_dir=data_dir, llm=llm, clock=clock)


def create_app(orc: Optional[Orchestrator] = None, run_scheduler: Optional[bool] = None,
               auth: Optional[Auth] = None, onboarding: Any = None) -> FastAPI:
    """``onboarding``: a factory returning an OnboardingService (tests); default: one on DATABASE_URL."""
    orc = orc or build_orchestrator(os.getenv("ORCH_DATA_DIR"))
    auth = auth or Auth.from_env()
    app = FastAPI(title="Learning Buddy Orchestrator", version=VERSION,
                  description="Dialogue Manager + deterministic kernel + Personalization Agent over the engines.")
    app.state.orc = orc
    app.state.auth = auth
    if not auth.enabled:
        log.warning("orchestrator API is OPEN: set ORCH_API_KEY / ORCH_STUDENT_KEYS before exposing it")

    @app.middleware("http")
    async def authenticate(request: Request, call_next):  # noqa: ANN001, ANN202
        request.state.principal = "*"
        if not auth.enabled and (why := localguard.refusal(request.headers, [])):
            return JSONResponse({"detail": why}, status_code=403)
        if auth.enabled and request.url.path.startswith("/api/") and request.url.path not in OPEN_PATHS:
            who = auth.identify(_token(request))
            if who is None:
                return JSONResponse({"detail": "missing or invalid API key"}, status_code=401)
            request.state.principal = who
        return await call_next(request)
    if run_scheduler is None:
        run_scheduler = os.getenv("ORCH_RUN_SCHEDULER", "1") == "1"
    if run_scheduler:
        orc.scheduler.run_forever(float(os.getenv("ORCH_SCHEDULER_EVERY_S", "60")))

    def ok(x: Any) -> JSONResponse:
        return JSONResponse(jsonable_encoder(x))

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": VERSION, "llm": orc.llm.backend.name,
                "schema_mode": "STRICT" if getattr(orc.llm.backend, "strict", False) else "JSON",
                "auth": "on" if auth.enabled else "off"}

    @app.get("/api/students/{sid}/memory")
    def memory(sid: str, request: Request) -> JSONResponse:
        _allow(request, sid)
        return ok(build_panel(orc, sid).model_dump())

    @app.get("/api/students/{sid}/memory/search")
    def memory_search(sid: str, request: Request, q: str, k: int = 5) -> JSONResponse:
        _allow(request, sid)
        from orchestrator.personalization.memory import MemoryUnavailable
        try:
            return ok({"facts": orc.recall(sid, q, max(1, min(k, 20)))})
        except MemoryUnavailable as e:  # no embedding model configured
            raise HTTPException(503, str(e)) from e

    @app.post("/api/students/{sid}/memory/learn")
    async def memory_learn(sid: str, request: Request) -> JSONResponse:
        _allow(request, sid)
        b = await request.json()
        orc.learn(sid, str(b["session_id"]), str(b["turn_id"]), str(b["text"]))
        return ok({"queued": True})

    @app.post("/api/students/{sid}/memory/action")
    async def memory_action(sid: str, request: Request) -> JSONResponse:
        _allow(request, sid)
        b = await request.json()
        req = TurnRequest(student_id=sid, session_id=b.pop("session_id", "s_panel"),
                          memory_action=MemoryAction.model_validate(b))
        return ok((await run_in_threadpool(orc.handle_turn, req)).model_dump())

    @app.get("/api/students/{sid}/memory/export")
    def export(sid: str, request: Request) -> JSONResponse:
        _allow(request, sid)
        return ok(export_all(orc, sid))

    @app.post("/api/students/{sid}/sessions/{ses}/close")
    def close(sid: str, ses: str, request: Request) -> JSONResponse:
        _allow(request, sid)
        return ok({"episode": orc.close_session(sid, ses)})

    @app.post("/api/students/{sid}/nightly")
    def nightly(sid: str, request: Request) -> JSONResponse:
        _allow(request, sid, service_only=True)
        return ok(orc.nightly(sid))

    @app.post("/api/scheduler/tick")
    def tick(request: Request, student_id: Optional[str] = None) -> JSONResponse:
        _allow(request, student_id, service_only=True)
        out: dict[str, Any] = {"fired": orc.scheduler.tick(student_id)}
        if student_id is None:  # the periodic jobs too (onboarding handoff retries, D39)
            out["periodic"] = orc.scheduler.run_periodic()
        return ok(out)

    @app.get("/api/students/{sid}/audit")
    def audit(sid: str, request: Request, limit: int = 50) -> JSONResponse:
        _allow(request, sid, service_only=True)
        return ok([r.model_dump() for r in orc.audit.rows(sid, limit)])

    @app.get("/api/students/{sid}/events")
    def events(sid: str, request: Request) -> JSONResponse:
        _allow(request, sid, service_only=True)
        return ok([e.model_dump() for e in orc.bus.history(sid)])

    if os.getenv("ORCH_ONBOARDING", "1") != "0":
        _mount_onboarding(app, orc, onboarding)
    return app


def _service_only(request: Request) -> None:
    # Onboarding creates the student id, so a student key has no id to be scoped to yet: the app backend (service
    # key) drives these routes on the student's behalf.
    _allow(request, None, service_only=True)


def _mount_onboarding(app: FastAPI, orc: Orchestrator, factory: Any = None) -> None:
    """/api/onboarding/... (onboarding/DESIGN.md). The service is made on the first request, on DATABASE_URL and the
    orchestrator's clock, so the API starts without a database.

    Handoff (D39): a commit calls ``orc.ingest_onboarding`` with the report straight away; the scheduler loop retries
    any report whose handoff has not succeeded (``hand_off_pending``), so a failed handoff is never lost.
    Events (D40): onboarding.event rows are published on this orchestrator's bus (``receive_onboarding_event``) right
    after the commit, and by the same scheduler sweep for anything left undelivered."""
    from fastapi import Depends

    from onboarding.api import install

    def make() -> Any:
        from backend.app.db.database import database_url
        from onboarding.service import OnboardingService
        return OnboardingService(database_url(), clock=orc.clock)

    def made() -> Any:
        svc = (factory or make)()
        if getattr(svc, "on_commit", None) is None:
            svc.on_commit = orc.ingest_onboarding
        if getattr(svc, "event_sink", None) is None:  # onboarding.event -> this orchestrator's bus (D40)
            svc.event_sink = orc.receive_onboarding_event
        return svc

    install(app, made, prefix="/api", dependencies=[Depends(_service_only)], warm=factory is None)

    def onboarding_handoff_sweep() -> list[dict[str, Any]]:
        from onboarding.api import _lock
        with _lock:
            svc = getattr(app.state, "onboarding", None)
            if svc is None:
                try:
                    svc = app.state.onboarding = made()
                except Exception:  # noqa: BLE001  no database here: nothing can be pending either
                    return []
        from onboarding.config import thresholds
        out = svc.hand_off_pending(int(thresholds()["handoff"]["sweep_limit"]))
        events = svc.deliver_events()
        return out + ([{"events": events}] if events["delivered"] or events["failed"] else [])

    orc.scheduler.periodic.append(onboarding_handoff_sweep)
    app.state.onboarding_sweep = onboarding_handoff_sweep


def _now() -> datetime:
    import demo_clock  # DEMO_TODAY: the demo's date
    return demo_clock.now().astimezone()
