"""/api/onboarding/chat/...: onboarding as a chat, one card per turn (orchestrator/onboarding/conversation.py).

    POST /api/onboarding/chat/start                      {} -> Turn (greeting + the first card)
    GET  /api/onboarding/chat/{session_id}               -> Turn (the open card, to resume)
    POST /api/onboarding/chat/{session_id}/reply         {"text": "..."} -> Turn   (the composer)
    POST /api/onboarding/chat/{session_id}/answer        CardAnswer -> Turn         (a card's controls)
"""
from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from orchestrator.onboarding.cards import CardAnswer, Turn


class ReplyIn(BaseModel):
    text: str


def install(app: Any, conversation: Callable[[], Any], prefix: str = "/api", dependencies: Any = None) -> None:
    r = APIRouter(prefix=f"{prefix}/onboarding/chat", dependencies=dependencies or [])

    def conv() -> Any:
        try:
            return conversation()
        except Exception as e:  # noqa: BLE001  no database: an honest 503, never a 500
            raise HTTPException(503, f"onboarding unavailable: {type(e).__name__}") from e

    @r.post("/start", response_model=Turn)
    def start() -> Turn:
        return conv().start()

    @r.get("/{session_id}", response_model=Turn)
    def current(session_id: str) -> Turn:
        return conv().current(session_id)

    @r.post("/{session_id}/reply", response_model=Turn)
    def reply(session_id: str, body: ReplyIn) -> Turn:
        return conv().reply(session_id, body.text)

    @r.post("/{session_id}/answer", response_model=Turn)
    def answer(session_id: str, body: CardAnswer) -> Turn:
        return conv().answer(session_id, body)

    app.include_router(r)
