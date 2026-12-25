"""HTTP API for onboarding (no frontend yet).

Mounted by the orchestrator API under ``/api`` (``/api/onboarding/...``, service key required when auth is on), or
run alone with ``python -m onboarding serve`` (``/onboarding/...``).

The host app provides the service through ``app.state.onboarding_factory`` (called once, on the first request, so a
host starts without a database); with no factory a service on ``database_url()`` is made. Uploads take the raw file
as the request body (``?filename=``), so no multipart dependency is needed."""
from __future__ import annotations

import os
import threading
from typing import Any, Callable, Optional

from fastapi.concurrency import run_in_threadpool
from fastapi import APIRouter, Body, FastAPI, HTTPException, Query, Request

from . import similarity as SIM
from .flow import AnswerError
from .models import AnswerIn, StepView
from .service import OnboardingError, OnboardingService

router = APIRouter(prefix="/onboarding", tags=["onboarding"])
_lock = threading.Lock()
# The service has one database connection: overlapping calls nested each other's transactions and left it stuck.
_calls = threading.RLock()


def _default_factory() -> OnboardingService:
    from backend.app.db.database import database_url
    return OnboardingService(database_url())


def svc(request: Request) -> OnboardingService:
    return _svc_of(request.app.state)


def _svc_of(st: Any) -> OnboardingService:
    s = getattr(st, "onboarding", None)
    if s is None:
        with _lock:
            s = getattr(st, "onboarding", None)
            if s is None:
                factory: Callable[[], OnboardingService] = getattr(st, "onboarding_factory", None) or _default_factory
                s = st.onboarding = factory()
    return s


def install(app: FastAPI, factory: Optional[Callable[[], OnboardingService]] = None, *, prefix: str = "",
            dependencies: Optional[list[Any]] = None, warm: bool = False) -> None:
    """Mount the router on a host app. ``warm``: load the KB now, in the background (a real database only)."""
    app.state.onboarding_factory = factory
    app.include_router(router, prefix=prefix, dependencies=dependencies or [])
    if warm and os.getenv("ONBOARDING_WARM_KB", "1") != "0":
        # the first onboarding call assembles the KB (20+ s): do it now, so the first "Done" on the Aim screen after
        # a restart does not wait for it
        def warm() -> None:
            try:
                _svc_of(app.state).rec.load_kb(copy=False)
            except Exception:  # noqa: BLE001 - only a head start; the first request loads it otherwise
                pass
        threading.Thread(target=warm, name="onboarding-kb-warm", daemon=True).start()


def _guard(fn, *a, **kw):
    try:
        with _calls:
            return fn(*a, **kw)
    except AnswerError as e:
        raise HTTPException(422, str(e)) from None
    except OnboardingError as e:
        raise HTTPException(404 if str(e).startswith("no ") else 409, str(e)) from None


@router.post("/sessions", response_model=StepView)
def start(request: Request, body: dict[str, Any] = Body(default_factory=dict)) -> StepView:
    return _guard(svc(request).start, student_id=body.get("student_id"), new_student_id=body.get("new_student_id"))


@router.get("/sessions/{session_id}", response_model=StepView)
def current(session_id: str, request: Request) -> StepView:
    return _guard(svc(request).current, session_id)


@router.post("/sessions/{session_id}/answers", response_model=StepView)
def answer(session_id: str, a: AnswerIn, request: Request) -> StepView:
    return _guard(svc(request).answer, session_id, a)


@router.post("/sessions/{session_id}/uploads/{kind}")
async def upload(session_id: str, kind: str, request: Request, filename: str = Query(...)) -> dict[str, Any]:
    data = await request.body()
    # off the event loop: waiting for _calls here would stall every request on the server
    res, view = await run_in_threadpool(_guard, svc(request).upload, session_id, kind, filename, data)
    return {"upload": res.model_dump(), "next": view.model_dump()}


@router.post("/sessions/{session_id}/edit/{question_id}", response_model=StepView)
def edit(session_id: str, question_id: str, request: Request) -> StepView:
    return _guard(svc(request).edit, session_id, question_id)


@router.get("/sessions/{session_id}/answered")
def answered(session_id: str, request: Request) -> list[dict[str, Any]]:
    """The answers that currently apply, so a client can offer "change something" and then call edit."""
    return _guard(svc(request).answered, session_id)


@router.get("/sessions/{session_id}/report")
def report(session_id: str, request: Request) -> dict[str, Any]:
    return _guard(svc(request).report, session_id)


@router.get("/students/{student_id}/report")
def student_report(student_id: str, request: Request) -> dict[str, Any]:
    """The newest committed assess.v1 report for a student, with what Personalize did with it."""
    rep = _guard(svc(request).latest_report, student_id)
    if rep is None:
        raise HTTPException(404, f"no onboarding report for {student_id}")
    return rep


@router.post("/sessions/{session_id}/pause")
def pause(session_id: str, request: Request) -> dict[str, str]:
    _guard(svc(request).pause, session_id)
    return {"status": "paused"}


@router.post("/sessions/{session_id}/resume", response_model=StepView)
def resume(session_id: str, request: Request) -> StepView:
    return _guard(svc(request).resume, session_id)


@router.get("/similarity")
def similarity(q: str, request: Request, kinds: str = "career,goal,track,skill", top_n: int = 10
               ) -> list[dict[str, Any]]:
    """Inspect what the Postgres matcher returns for some text (for tuning and for the admin panel later)."""
    with _calls:
        return SIM.match(svc(request).store.conn(), q, [k.strip() for k in kinds.split(",") if k.strip()], top_n=top_n)


def create_app(factory: Optional[Callable[[], OnboardingService]] = None) -> FastAPI:
    app = FastAPI(title="Onboarding", version="1")
    install(app, factory)
    return app
