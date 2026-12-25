"""Onboarding contracts (Pydantic v2). The HTTP layer, the CLI and the tests all speak these."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

QuestionKind = Literal["single", "multi", "text", "number", "scale", "upload", "confirm"]
Flag = Literal["none", "not_sure", "skipped"]
EvidenceLabel = Literal["unknown", "self_declared", "backed", "verified"]

# Reserved option values the UI renders as extra choices. They never collide with KB ids (those contain ':' or '_').
OTHER, NONE, NOT_SURE, SKIP = "__other__", "__none__", "__not_sure__", "__skip__"


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- questions
class Option(_M):
    value: str
    label: str
    detail: dict[str, Any] = Field(default_factory=dict)  # pros / cons, why matched, source
    preselected: bool = False


class Question(_M):
    id: str
    step: str
    kind: QuestionKind
    prompt: str
    options: list[Option] = Field(default_factory=list)
    allow_other: bool = False
    allow_none: bool = False
    allow_not_sure: bool = False
    allow_skip: bool = False
    max_select: Optional[int] = None
    ranked: bool = False
    min: Optional[float] = None
    max: Optional[float] = None
    upload_kind: Optional[str] = None
    context: dict[str, Any] = Field(default_factory=dict)  # summary shown with a confirm (extraction, report)

    def choice_values(self) -> set[str]:
        vals = {o.value for o in self.options}
        for on, v in ((self.allow_other, OTHER), (self.allow_none, NONE), (self.allow_not_sure, NOT_SURE),
                      (self.allow_skip, SKIP)):
            if on:
                vals.add(v)
        return vals


# ---------------------------------------------------------------- answers
class AnswerIn(_M):
    """What the UI sends. Radio: one value in `selected`. Checkboxes: many (in rank order when ranked).
    "Other" = OTHER in `selected` plus `other_text`. Text / number questions use `value`."""
    question_id: str
    selected: list[str] = Field(default_factory=list)
    other_text: Optional[str] = None
    value: Optional[Any] = None
    idempotency_key: Optional[str] = None

    @field_validator("other_text")
    @classmethod
    def _strip(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip()
        return v[:2000] or None


class Answer(_M):
    question_id: str
    selected: list[str] = Field(default_factory=list)
    other_text: Optional[str] = None
    value: Optional[Any] = None
    flags: list[Flag] = Field(default_factory=list)
    resolved: dict[str, Any] = Field(default_factory=dict)

    @property
    def picks(self) -> list[str]:
        """Selected option values without the reserved extras."""
        return [s for s in self.selected if s not in (OTHER, NONE, NOT_SURE, SKIP)]


# ---------------------------------------------------------------- extraction
class CourseRow(_M):
    code: str
    title: str = ""
    credits: Optional[float] = None
    grade: Optional[str] = None
    term: str = ""
    status: Literal["completed", "backlog", "current"] = "completed"
    in_catalogue: Optional[bool] = None
    line_no: Optional[int] = None
    sheet_code: Optional[str] = None      # the code as the sheet wrote it, when the KB spells it differently


class GradesheetExtraction(_M):
    courses: list[CourseRow] = Field(default_factory=list)
    cpi: Optional[float] = None
    spi: dict[str, float] = Field(default_factory=dict)
    programme_hint: Optional[str] = None
    current_semester: Optional[int] = None
    year_of_study: Optional[int] = None
    earned_credits: Optional[float] = None
    terms: list[str] = Field(default_factory=list)
    pending_references: list[str] = Field(default_factory=list)  # codes not in our catalogue
    unparsed_lines: int = 0
    warnings: list[str] = Field(default_factory=list)


class ResumeItem(_M):
    section: Literal["education", "projects", "experience", "por", "skills", "achievements", "activities", "other"]
    text: str
    dates: list[str] = Field(default_factory=list)
    has_output_link: bool = False
    skills: list[dict[str, Any]] = Field(default_factory=list)    # concept_mentions hits
    signals: list[dict[str, Any]] = Field(default_factory=list)   # closest career signals (PORs, activities)


class ResumeExtraction(_M):
    items: list[ResumeItem] = Field(default_factory=list)
    skills: list[dict[str, Any]] = Field(default_factory=list)    # union of mentioned skills
    warnings: list[str] = Field(default_factory=list)


class UploadResult(_M):
    upload_id: str
    kind: str
    status: Literal["extracted", "unreadable", "rejected"]
    extraction: dict[str, Any] = Field(default_factory=dict)
    redactions: dict[str, int] = Field(default_factory=dict)
    message: str = ""


# ---------------------------------------------------------------- evidence and assessment
class EvidenceClaim(_M):
    claim_id: str
    skill_id: str
    branch: str = ""
    source_kind: Literal["grade", "resume_skill", "resume_project", "internship", "por", "activity", "self_report",
                         "diagnostic"]
    label: EvidenceLabel
    score: Optional[float] = None
    self_confidence: Optional[float] = None
    source_ref: str
    independence_group: str
    evidence_strength: Literal["assessed", "graded", "self_declared"]
    detail: dict[str, Any] = Field(default_factory=dict)


class StepView(_M):
    """What the UI renders next: a question, or the end of onboarding."""
    session_id: str
    step: str
    question: Optional[Question] = None
    done: bool = False
    progress: dict[str, Any] = Field(default_factory=dict)
    notice: Optional[str] = None
