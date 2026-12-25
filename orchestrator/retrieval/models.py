"""Retrieval contracts (Pydantic v2, CLAUDE.md 5): candidates, fact cards, results, the student's context."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

EntityType = Literal["course", "skill", "topic", "goal", "role_track", "career", "resource", "opportunity"]
EmptyReason = Literal["NO_MATCH", "NOT_IN_KB", "NOT_INGESTED_YET", "OUT_OF_SCOPE"]


class Candidate(BaseModel):
    entity_ref: str
    entity_type: EntityType
    label: str
    score: float
    method: Literal["exact", "fuzzy", "embedding", "reference"]
    detail: dict[str, Any] = Field(default_factory=dict)


class Resolution(BaseModel):
    """RESOLVED: ``candidates[0]`` is the entity. AMBIGUOUS: ask the student with ``candidates`` as options.
    NO_MATCH: nothing above threshold; the reply says the KB has nothing by that name."""
    text: str
    decision: Literal["RESOLVED", "AMBIGUOUS", "NO_MATCH"]
    candidates: list[Candidate] = Field(default_factory=list)
    method: Optional[Literal["exact", "fuzzy", "embedding", "reference"]] = None

    @property
    def entity(self) -> Optional[Candidate]:
        return self.candidates[0] if self.decision == "RESOLVED" else None


class Personal(BaseModel):
    """The student's own status for the card's entity; null fields mean "not applicable"."""
    eligible: Optional[bool] = None
    missing_prereqs: list[str] = Field(default_factory=list)
    completed: Optional[bool] = None
    current: Optional[bool] = None
    in_plan_term: Optional[str] = None
    mastery: Optional[float] = None
    gap: Optional[float] = None


class FactCard(BaseModel):
    fact_id: str                      # stable: "kb:course:CHE221", "kb:skill_of:CHE221:S004"
    entity_ref: str
    entity_type: str
    fields: dict[str, Any] = Field(default_factory=dict)
    personal: Optional[Personal] = None
    text: str                         # one line, rendered by a fixed template per card kind (design doc 5.1)
    source: dict[str, Any] = Field(default_factory=dict)  # source_type, source_url, as_of, ingest_run_id
    flags: list[str] = Field(default_factory=list)        # inferred, pending_reference, stale, rough_match
    rank_score: float = 0.0


class RetrievalResult(BaseModel):
    plan_id: str
    ask_type: str
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    cards: list[FactCard] = Field(default_factory=list)
    lead: Optional[str] = None        # one framing line in plain words ("Three electives teach SQL:")
    list_handle: Optional[str] = None
    truncated: Optional[dict[str, int]] = None
    empty_reason: Optional[EmptyReason] = None
    empty_text: Optional[str] = None
    ambiguous: Optional[Resolution] = None  # a mention needs the student to choose: the kernel asks
    entities: list[dict[str, Any]] = Field(default_factory=list)  # what the reply shows: for the shown-entity log


class StudentContext(BaseModel):
    """What the tools need about the one student in the session (single user: no other student is reachable).
    Built by the kernel from the engine services (R-D1 interim, until S0.2 points them at Postgres)."""
    student_id: str
    programme_id: Optional[str] = None
    dept: Optional[str] = None
    cpi: Optional[float] = None
    current_term: Optional[str] = None
    completed: list[str] = Field(default_factory=list)
    current: list[str] = Field(default_factory=list)
    backlogs: list[str] = Field(default_factory=list)
    plan_terms: dict[str, str] = Field(default_factory=dict)   # course code -> planned term
    pins: dict[str, str] = Field(default_factory=dict)
    mastery: dict[str, float] = Field(default_factory=dict)    # engine skill id -> p_mastery
    goal_refs: list[str] = Field(default_factory=list)         # goal profile ids of active goals
    interests: list[str] = Field(default_factory=list)         # ACTIVE memory entries about interests (RC)
    remaining_slot_credits: dict[str, float] = Field(default_factory=dict)

    def prefer_refs(self) -> list[str]:
        return ([f"course:{c}" for c in [*self.current, *self.plan_terms, *self.completed, *self.pins]]
                + [f"goal:{g}" for g in self.goal_refs] + [f"skill:{s}" for s in self.mastery])
