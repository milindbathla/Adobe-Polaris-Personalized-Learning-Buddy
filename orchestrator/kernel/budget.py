"""Question budget (main 5.3): the agent asks the orchestrator to ask; the kernel decides when.

priority(q) = 0.4 tier/4 + 0.35 urgency + 0.25 (1 - c) - 0.2 n_today   (weights are placeholders)
Rules: <= 1 follow-up per assistant turn and only after the request is answered; <= 3 per session and 5 per
week; never during an assessment; never as the first reply of a session unless a related intent is due
within 48 h; a declined or ignored question waits 14 days; after two declines it is dropped.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any, Optional

from orchestrator.contracts.schemas import FollowUpRequest
from orchestrator.memory.stores import StateStore, parse_dt

PER_SESSION = int(os.getenv("ORCH_QUESTIONS_PER_SESSION", "3"))
PER_WEEK = int(os.getenv("ORCH_QUESTIONS_PER_WEEK", "5"))
COOLDOWN_DAYS = 14
QUESTION_TTL_DAYS = 14


def priority(tier: int, urgency: float, confidence: float, n_today: int) -> float:
    return round(0.4 * tier / 4 + 0.35 * urgency + 0.25 * (1 - confidence) - 0.2 * n_today, 4)


def urgency_for(due: Optional[datetime], now: datetime, prep_days: int = 3) -> float:
    """1 inside the prep window of the related date, decaying linearly to 0 over 30 days."""
    if due is None:
        return 0.0
    days = (due - now).total_seconds() / 86400
    if days <= prep_days:
        return 1.0
    return round(max(0.0, 1 - (days - prep_days) / 30), 4)


class QuestionBudget:
    def __init__(self, state: StateStore, clock: Any = None):
        self.state = state
        self.clock = clock

    def enqueue(self, q: FollowUpRequest) -> FollowUpRequest:
        if self.clock is not None:
            q.created_at = self.clock().isoformat()

        now = self.clock() if self.clock is not None else None

        def f(d: dict[str, Any]) -> FollowUpRequest:
            # one question per subject. A re-proposal (the nightly reflection proposes again every night) keeps
            # the subject's history: two declines drop it for good, a decline / ignore waits out the cooldown,
            # and an answer settles it for the cooldown period.
            same = [(k, v) for k, v in d["questions"].items() if v["about"] == q.about]
            for k, v in same:
                if v.get("declines", 0) >= 2 or v["status"] == "DROPPED":
                    return FollowUpRequest.model_validate(v)
                recent = bool(now and v.get("asked_at") and
                              parse_dt(v["asked_at"]) > now - timedelta(days=COOLDOWN_DAYS))
                if v["status"] in ("ANSWERED", "DECLINED", "IGNORED") and recent:
                    return FollowUpRequest.model_validate(v)
            for k, v in same:
                q.declines = max(q.declines, v.get("declines", 0))
                if v["status"] in ("PENDING", "ASKED", "DECLINED", "IGNORED", "ANSWERED"):
                    del d["questions"][k]
            d["questions"][q.question_id] = q.model_dump()
            return q

        return self.state.update(q.student_id, f)

    def counts(self, d: dict[str, Any], session_id: str, now: datetime) -> tuple[int, int, int]:
        asked = d["budget"]["asked"]
        n_session = sum(1 for a in asked if a["session_id"] == session_id)
        n_week = sum(1 for a in asked if parse_dt(a["at"]) >= now - timedelta(days=7))
        n_today = sum(1 for a in asked if parse_dt(a["at"]).date() == now.date())
        return n_session, n_week, n_today

    def pick(self, sid: str, session_id: str, now: datetime, *, first_reply: bool, assessment_open: bool,
             weekly_checkin: bool = False) -> Optional[FollowUpRequest]:
        """Choose at most one question to append now, and mark it ASKED."""
        if assessment_open:
            return None

        def f(d: dict[str, Any]) -> Optional[FollowUpRequest]:
            n_s, n_w, n_t = self.counts(d, session_id, now)
            if not weekly_checkin and (n_s >= PER_SESSION or n_w >= PER_WEEK):
                return None
            best: Optional[FollowUpRequest] = None
            for v in d["questions"].values():
                q = FollowUpRequest.model_validate(v)
                if q.status not in ("PENDING", "IGNORED", "DECLINED"):
                    continue
                if parse_dt(q.created_at) < now - timedelta(days=QUESTION_TTL_DAYS) and q.status == "PENDING":
                    continue
                if q.declines >= 2:
                    continue
                if q.asked_at and parse_dt(q.asked_at) > now - timedelta(days=COOLDOWN_DAYS) and \
                        q.status in ("IGNORED", "DECLINED"):
                    continue
                if first_reply and not (q.why_now == "INTENT_DUE_SOON" and q.urgency >= 0.95):
                    continue
                q.priority = priority(q.tier_unlocked, q.urgency, q.entry_confidence, n_t)
                if best is None or q.priority > best.priority:
                    best = q
            if best is None:
                return None
            best.status, best.asked_at = "ASKED", now.isoformat()
            d["questions"][best.question_id] = best.model_dump()
            d["budget"]["asked"].append({"question_id": best.question_id, "at": now.isoformat(),
                                         "session_id": session_id})
            return best

        return self.state.update(sid, f)

    def mark(self, sid: str, question_id: str, status: str) -> Optional[FollowUpRequest]:
        def f(d: dict[str, Any]) -> Optional[FollowUpRequest]:
            v = d["questions"].get(question_id)
            if not v:
                return None
            q = FollowUpRequest.model_validate(v)
            q.status = status  # type: ignore[assignment]
            if status in ("DECLINED", "IGNORED"):
                q.declines += 1
                if q.declines >= 2:
                    q.status = "DROPPED"
            d["questions"][question_id] = q.model_dump()
            return q

        return self.state.update(sid, f)

    def expire_ignored(self, sid: str, session_id: str) -> None:
        """A question asked in an earlier turn and not answered counts as ignored."""
        def f(d: dict[str, Any]) -> None:
            for k, v in d["questions"].items():
                if v["status"] == "ASKED":
                    v["status"] = "IGNORED"
                    v["declines"] = v.get("declines", 0) + 1
                    if v["declines"] >= 2:
                        v["status"] = "DROPPED"
        self.state.update(sid, f)

    def open_asked(self, sid: str) -> list[FollowUpRequest]:
        return [FollowUpRequest.model_validate(v) for v in self.state.load(sid)["questions"].values()
                if v["status"] == "ASKED"]
