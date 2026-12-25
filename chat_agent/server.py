"""HTTP API (chat_agent_plan.md 2.1): the three chat endpoints the website already calls, with the same request and
reply shapes the orchestrator used, plus health and forget.

    POST /api/turn                          {student_id, session_id, text, pasted_blocks?, ui_context?, msg_id?}
    POST /api/cards/{card_id}/respond       {student_id, session_id, option_id}
    GET  /api/students/{sid}/turns          ?limit&before
    POST /api/students/{sid}/forget-chats   {confirm: "FORGET MY CHATS"}   (decision C3)
    GET  /api/health

Auth: the service key (CHAT_AGENT_API_KEY, else ORCH_API_KEY, the key the website already holds) as
``Authorization: Bearer`` or ``x-api-key``. With no key set the API is open, for local development only.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import re
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse

from .agent import ChatAgent
from .config import Settings
from .gateway import HttpGateway
from .guard import ChatGuard, Memory
from .llm import backend_for
from . import trace
from .store import ChatStore

log = logging.getLogger(__name__)
SESSION_RX = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
SID_RX = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
FORGET_PHRASE = "FORGET MY CHATS"


def build_agent(settings: Optional[Settings] = None) -> ChatAgent:
    s = settings or Settings.from_env()
    trace.install_litellm()
    return ChatAgent(s, ChatStore(s.database_url), HttpGateway(s.gateway_url, s.gateway_key),
                     backend_for(s.main, s.timeout_s), backend_for(s.sub, s.timeout_s),
                     guard=ChatGuard(), memory=Memory(s.orch_url, s.orch_key),
                     simple=backend_for(s.simple, s.timeout_s) if s.simple else None,
                     reviewer=backend_for(s.review, s.timeout_s) if s.review else None)


def create_app(agent: Optional[ChatAgent] = None, api_key: Optional[str] = None) -> FastAPI:
    agent = agent or build_agent()
    key = agent.s.api_key if api_key is None else api_key
    app = FastAPI(title="Polaris chat agent", version="0.1")
    if not key:
        log.warning("chat agent API is OPEN: set CHAT_AGENT_API_KEY (or ORCH_API_KEY) before exposing it")

    @app.middleware("http")
    async def authenticate(request: Request, call_next):  # noqa: ANN001, ANN202
        if key and request.url.path.startswith("/api/") and request.url.path != "/api/health":
            got = request.headers.get("x-api-key") or ""
            authz = request.headers.get("authorization") or ""
            if authz.lower().startswith("bearer "):
                got = authz[7:].strip()
            if not hmac.compare_digest(got.encode(), key.encode()):
                return JSONResponse({"error": "UNAUTHORIZED", "message": "missing or wrong key"}, status_code=401)
        return await call_next(request)

    def student(sid: Any) -> str:
        if not isinstance(sid, str) or not SID_RX.fullmatch(sid):
            raise HTTPException(422, "student_id is invalid")
        if not agent.store.student_exists(sid):
            raise HTTPException(404, f"no student {sid}")
        return sid

    def session(v: Any) -> str:
        if not isinstance(v, str) or not SESSION_RX.fullmatch(v):
            raise HTTPException(422, "session_id is invalid")
        return v

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "service": "chat_agent", "llm": agent.s.main.model, "llm_offline": agent.main.offline,
                "subagent_llm": agent.s.sub.model, "skills": sorted(agent.skills.skills),
                "subagents": sorted(agent.agents)}

    # A turn blocks for as long as the model takes: the async handlers read the body, then run the rest off the event
    # loop, so other requests are still answered.
    def run_turn(b: dict[str, Any]) -> JSONResponse:
        sid, ses = student(b.get("student_id")), session(b.get("session_id"))
        text = b.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise HTTPException(422, "text must be 1-4000 characters")
        try:
            reply = agent.handle_turn(sid, ses, text, b.get("pasted_blocks") or [], b.get("ui_context") or {},
                                      b.get("msg_id") if isinstance(b.get("msg_id"), str) else None)
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        return JSONResponse(reply)

    @app.post("/api/turn")
    async def turn(request: Request) -> JSONResponse:
        return await run_in_threadpool(run_turn, await request.json())

    def run_card(card_id: str, b: dict[str, Any]) -> JSONResponse:
        sid, ses = student(b.get("student_id")), session(b.get("session_id"))
        option = b.get("option_id")
        if not isinstance(option, str) or not option:
            raise HTTPException(422, "option_id is required")
        try:
            return JSONResponse(agent.respond_card(sid, ses, card_id, option))
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e

    @app.post("/api/cards/{card_id}/respond")
    async def card(card_id: str, request: Request) -> JSONResponse:
        return await run_in_threadpool(run_card, card_id, await request.json())

    @app.get("/api/students/{sid}/turns")
    def turns(sid: str, limit: int = 50, before: Optional[str] = None) -> JSONResponse:
        return JSONResponse(agent.turns(student(sid), max(1, min(200, limit)), before))

    @app.get("/api/students/{sid}/progress")
    def progress(sid: str, after: int = 0) -> JSONResponse:
        return JSONResponse(agent.progress.read(student(sid), after))

    @app.get("/api/students/{sid}/progress/stream")
    async def progress_stream(sid: str) -> StreamingResponse:
        """Server-sent events: one ``data:`` line per new step, then ``event: end``."""
        who = student(sid)

        async def events():  # noqa: ANN202
            seen, idle = 0, 0
            old = agent.progress.read(who)
            old = old["turn_id"] if not old["active"] else None  # a finished turn's lines are not this reply's
            while idle < 600:  # a quiet connection is closed after about four minutes
                r = agent.progress.read(who, seen)
                if r["turn_id"] == old:
                    idle += 1
                    if idle > 8:  # no turn began within about three seconds: nothing to show
                        yield "event: end\ndata: {}\n\n"
                        return
                    await asyncio.sleep(0.4)
                    continue
                for e in r["events"]:
                    seen = e["seq"]
                    yield f"data: {json.dumps(e)}\n\n"
                if not r["active"] and (seen or r["turn_id"]):
                    yield "event: end\ndata: {}\n\n"
                    return
                idle = 0 if r["events"] else idle + 1
                await asyncio.sleep(0.4)

        return StreamingResponse(events(), media_type="text/event-stream")

    def run_forget(sid: str, b: dict[str, Any]) -> JSONResponse:
        if b.get("confirm") != FORGET_PHRASE:  # typed confirmation, never a tap (plan 6.1)
            raise HTTPException(422, f'type the confirmation exactly: {{"confirm": "{FORGET_PHRASE}"}}')
        return JSONResponse({"ok": True, "deleted": agent.forget(student(sid))})

    @app.post("/api/students/{sid}/forget-chats")
    async def forget(sid: str, request: Request) -> JSONResponse:
        return await run_in_threadpool(run_forget, sid, await request.json())

    return app
