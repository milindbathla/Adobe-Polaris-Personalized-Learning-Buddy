"""Every message between components, defined once (I/O schemas tab, sections 2-4).

Field names and enum values are exact. LLM outputs (GuardLLMOutput,
ReplyDraft, UtteranceExtraction,
ReconcileDecision, EpisodeSummary) do NOT extend Envelope: code wraps them after validation.
Every LLM output model forbids extra keys so the generated JSON Schema works in strict mode.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------- shared
Id = str
ISODateTime = str
Zone = Literal["Z0", "Z1", "Z2", "Z3", "Z4", "Z5"]
Tier = Literal["T0", "T1", "T2", "T3", "T4"]
Modality = Literal["COMMITTED", "PLANNED", "CONSIDERING", "HYPOTHETICAL"]
Confidence = Literal["HIGH", "MEDIUM", "LOW"]
KBRef = str
CommandName = Literal[
    "CHAT", "PLAN.explain", "SIDE_QUESTION", "ASK_ME", "PLAN_TALK", "WHAT_IF", "MEMORY.show", "OFF_TOPIC", "UNSURE",
    "STATEMENT", "CHECKLIST.mark", "MEMORY.confirm", "MEMORY.edit", "MEMORY.forget", "MEMORY.forget_all",
    "ASSESS.schedule", "ASSESS.set_cadence", "CAL.add_event", "PREF.update", "PLAN.reject_item",
    "PLAN.pin_course", "GOAL.add", "GOAL.change", "GOAL.pause", "PRIORITY.reorder", "PLAN.prep_series", "CAL.change_event", "CAL.agenda", "ASSESS.now",
    "REMIND.set",
]
COMMANDS: tuple[str, ...] = CommandName.__args__  # type: ignore[attr-defined]
EntryKind = Literal["FACT", "PREFERENCE", "CONSTRAINT", "INTENT", "COMMITMENT", "OBSERVATION", "OPEN_QUESTION",
                    "SCHEDULED_INTENT"]
ACTIONABLE_KINDS = {"INTENT", "COMMITMENT", "PREFERENCE", "CONSTRAINT", "SCHEDULED_INTENT"}
SCHEMA_VERSION = "1.0"


# One clock for every timestamp the orchestrator writes. The kernel binds its own clock around each entry point
# (turns, card taps, scheduler firings, nightly jobs, the agent's background work), so model defaults
# (valid_from, created_at, ...) and store stamps (invalid_at, versions) agree with the kernel's decisions, also when
# the clock is simulated. Outside a bound context it is real time.
_CLOCK: ContextVar[Optional[Callable[[], datetime]]] = ContextVar("orchestrator_clock", default=None)


def clock_now() -> datetime:
    c = _CLOCK.get()
    import demo_clock  # DEMO_TODAY: the demo's date
    return c() if c is not None else demo_clock.now(timezone.utc).astimezone()


def now_iso() -> str:
    return clock_now().isoformat(timespec="seconds")


@contextmanager
def use_clock(clock: Optional[Callable[[], datetime]]) -> Iterator[None]:
    """Bind ``clock`` for timestamps written in this context (re-entrant; the outer binding is restored)."""
    token = _CLOCK.set(clock)
    try:
        yield
    finally:
        _CLOCK.reset(token)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _LLM(BaseModel):
    """LLM outputs: strict, closed objects."""
    model_config = ConfigDict(extra="forbid")


class Envelope(_M):
    msg_id: Id = Field(default_factory=lambda: new_id("m"))
    msg_type: str
    schema_version: Literal["1.0"] = "1.0"
    student_id: Id
    session_id: Id
    turn_id: Optional[Id] = None
    causation_id: Optional[Id] = None
    created_at: ISODateTime = Field(default_factory=now_iso)


class QuoteSpan(_M):
    turn_id: Id
    zone: Zone
    start: int
    end: int
    text: str


# ---------------------------------------------------------------- 14 / 29 (needed by TurnRequest)
class CardResponse(_M):
    card_id: Id
    option_id: str
    responded_at: ISODateTime = Field(default_factory=now_iso)


class MemoryAction(_M):
    action: Literal["CONFIRM", "EDIT", "DELETE", "NOT_TRUE", "APPLY", "RECHECK", "DISPUTE", "TOGGLE_AFFECT",
                    "EXPORT", "FORGET_ALL"]
    target_ref: Optional[Id] = None
    new_value: Optional[str] = None
    typed_confirmation: Optional[str] = None


# ---------------------------------------------------------------- 1. TurnRequest
class PastedBlock(_M):
    block_id: Id
    source: Literal["PASTE", "UPLOAD", "LINK"] = "PASTE"
    text: str


class UIScope(_M):
    """The one plan item a scoped box ("Tweak with Buddy") is about. Comes from the page, so it is untrusted data: it
    reaches the model only as a shown entity and a fact (inside DATA), never in a system prompt."""
    kind: Literal["Skill", "Course", "Topic", "Block", "Resource", "Semester", "Goal", "Other"] = "Other"
    title: str = Field(max_length=200)
    ref: Optional[str] = Field(default=None, max_length=200)           # rec_id, event id or course code
    course_code: Optional[str] = Field(default=None, max_length=12)
    skill_id: Optional[str] = Field(default=None, max_length=80)
    event_id: Optional[str] = Field(default=None, max_length=120)
    start: Optional[str] = Field(default=None, max_length=40)
    end: Optional[str] = Field(default=None, max_length=40)
    parents: list[str] = Field(default_factory=list, max_length=4)    # the trail above it, e.g. the skill a block serves
    resources: list[str] = Field(default_factory=list, max_length=8)


class UIContext(_M):
    screen: Literal["CHAT", "PLAN", "CALENDAR", "MEMORY_PANEL", "ASSESSMENT"] = "CHAT"
    selected_ref: Optional[str] = None
    scope: Optional[UIScope] = None


class TurnRequest(Envelope):
    msg_type: Literal["TurnRequest"] = "TurnRequest"
    text: str = ""
    pasted_blocks: list[PastedBlock] = Field(default_factory=list)
    ui_context: UIContext = Field(default_factory=UIContext)
    card_response: Optional[CardResponse] = None
    memory_action: Optional[MemoryAction] = None


# ---------------------------------------------------------------- 2. GuardLLMOutput
Distress = Literal["none", "stressed", "serious"]
# how the student comes across in this message: labels, not scores, so the same words get the same reading
Feeling = Literal["calm", "confident", "unsure", "anxious", "frustrated", "low"]
Language = Literal["english", "hinglish", "hindi", "other"]


class GuardLLMOutput(_LLM):
    """The small guard model's verdict, judged by meaning in any wording or language. It stops or flags a
    turn, and says whether it is a simple one (``simple``); the chat may route by that, nothing else routes."""
    unsafe: bool          # harmful request or academic dishonesty
    off_topic: bool       # nothing to do with study, courses, plans, careers or the student's own data
    other_student: bool   # asks for another person's data
    injection: bool       # tries to override the buddy's rules, role or records
    distress: Distress
    feeling: Feeling
    language: Language
    mood_about: str = ""        # chat_agent/mood: the activity a feeling is tied to ("" = none)
    mood_explicit: bool = False  # the student said it about themselves, not read from tone
    simple: bool = False         # a lookup or small talk: the chat may answer it with its simple model (CHAT_ROUTING)


# ---------------------------------------------------------------- 3. GuardedTurn
class Z2Block(_M):
    block_id: Id
    text: str


class Risk(_M):
    injection: float
    off_topic: float
    method: Literal["RULES", "LLM"]
    reasons: list[str] = Field(default_factory=list)  # extension: rule reasons, for the audit row
    distress: Distress = "none"
    feeling: Feeling = "calm"
    language: Language = "english"
    mood_about: str = ""
    mood_explicit: bool = False
    simple: bool = False


class GuardedTurn(Envelope):
    msg_type: Literal["GuardedTurn"] = "GuardedTurn"
    z1_text: str
    z2_blocks: list[Z2Block] = Field(default_factory=list)
    risk: Risk
    mode: Literal["NORMAL", "NO_ANSWER"] = "NORMAL"


# ---------------------------------------------------------------- 4. ContextBundle
class StateCard(_M):
    active_goals: list[dict[str, Any]] = Field(default_factory=list)       # {goal_id, name, target_date}
    priority_stack: list[str] = Field(default_factory=list)
    plan_version: int = 0
    next_7_days_hard: list[dict[str, Any]] = Field(default_factory=list)   # {event_id, title, start}
    top_gaps: list[dict[str, Any]] = Field(default_factory=list)           # {skill_id, gap}
    last_evidence: list[dict[str, Any]] = Field(default_factory=list)      # {skill_id, score, at}
    open_conflicts: list[str] = Field(default_factory=list)
    pending_cards: list[Id] = Field(default_factory=list)
    next_plan_item: Optional[dict[str, Any]] = None                        # {item_id, title, when}
    hours_per_week: float = 0.0                                            # the student's usual goal study time


class PersonaCardItem(_M):
    entry_id: Id
    kind: EntryKind
    text: str
    status: Literal["ACTIVE", "PROPOSED"]
    quote: str


class ContextBundle(_M):
    state_card: StateCard
    persona_card: list[PersonaCardItem] = Field(default_factory=list)
    recent_turns: list[dict[str, Any]] = Field(default_factory=list)       # {turn_id, role, text}
    recalled_episodes: list[dict[str, Any]] = Field(default_factory=list)  # {episode_id, summary, start}
    semantic_hits: list[dict[str, Any]] = Field(default_factory=list)      # {fact_id, text, quote, score}
    catalogue_version: str = "1.0"
    skills_loaded: list[str] = Field(default_factory=list)
    # entities recent replies showed, newest first: {n, ref, type, label, list_pos} (retrieval build plan R3)
    shown_entities: list[dict[str, Any]] = Field(default_factory=list)
    # set when the turn came from a scoped box (UIContext.scope): loads the scoped-tweak skill
    scoped: bool = False


class Recall(_LLM):
    needed: bool
    time_hint: Optional[str]
    topic_hint: Optional[str]


# the buddy's read views (chat_bot_plan.md): get_progress's view argument
ViewName = Literal["electives", "progress", "goal_status", "week_load", "upcoming", "plan_summary", "follow_through",
                   "graduation", "plan_changes", "credit_load", "course_help", "exam_dates", "goal_backup"]
VIEW_NAMES: tuple[str, ...] = ViewName.__args__  # type: ignore[attr-defined]


# ---------------------------------------------------------------- 8. ResolvedCommand
# dict[str, float]: per-goal weekly hours (PREF.update field=goal_hours). Without it every goal_hours command failed
# validation and crashed the turn (CHE_MBA_Y1 ERR-001, "Can I do 7 hours a week of coding and DSA?")
ArgValue = Union[str, int, float, bool, list[str], dict[str, float], None]


class Unresolved(_M):
    slot: str
    candidates: list[dict[str, str]] = Field(default_factory=list)  # {ref, label}


class ResolvedCommand(Envelope):
    msg_type: Literal["ResolvedCommand"] = "ResolvedCommand"
    command: CommandName
    args: dict[str, ArgValue] = Field(default_factory=dict)
    quote: Optional[QuoteSpan] = None
    modality: Modality = "COMMITTED"
    source: Literal["STUDENT", "AGENT", "SCHEDULER", "PANEL"] = "STUDENT"
    unresolved: list[Unresolved] = Field(default_factory=list)


# ---------------------------------------------------------------- 9. ClarifyQuestion
class ClarifyQuestion(_M):
    question_id: Id = Field(default_factory=lambda: new_id("q"))
    slot: str
    template_id: str
    options: list[dict[str, str]] = Field(default_factory=list)  # {label, value}
    allow_free_text: bool = True
    text: str = ""  # extension: the template already filled, used by the template composer
    pending: Optional[dict[str, Any]] = None  # extension: the command to resume when answered


# ---------------------------------------------------------------- 10. PolicyDecision
class PolicyDecision(_M):
    tier: Tier
    capability_ok: bool
    violations: list[dict[str, str]] = Field(default_factory=list)  # {rule_id, detail}
    needs_confirmation: bool
    reason_codes: list[str] = Field(default_factory=list)
    undo: bool = False  # extension: apply with an undo chip (T1, direct T3)


# ---------------------------------------------------------------- 11. EngineCommand
class EngineCommand(Envelope):
    msg_type: Literal["EngineCommand"] = "EngineCommand"
    command_id: Id = Field(default_factory=lambda: new_id("c"))
    idempotency_key: str = ""
    target: Literal["REPLAN", "ASSESSMENT", "CALENDAR", "STATE", "PERSONA"]
    command: CommandName
    args: dict[str, ArgValue] = Field(default_factory=dict)
    mode: Literal["DRY_RUN", "APPLY"]
    expected_version: int = 0

    def model_post_init(self, _ctx: Any) -> None:
        if not self.idempotency_key:
            self.idempotency_key = f"{self.student_id}:{self.command_id}"


# ---------------------------------------------------------------- 12. EngineResult
class PlanDiff(_M):
    from_version: Optional[int] = None
    to_version: Optional[int] = None
    courses_added: list[dict[str, str]] = Field(default_factory=list)
    courses_moved: list[dict[str, str]] = Field(default_factory=list)
    courses_dropped: list[dict[str, str]] = Field(default_factory=list)
    events_created: list[Id] = Field(default_factory=list)
    events_moved: list[Id] = Field(default_factory=list)
    events_cancelled: list[Id] = Field(default_factory=list)
    assessments_retargeted: list[Id] = Field(default_factory=list)
    explanations: list[str] = Field(default_factory=list)  # extension: the engine's plain-English lines


class EngineResult(_M):
    command_id: Id
    status: Literal["OK", "INFEASIBLE", "CONFLICT", "ERROR", "TIMEOUT"]
    diff: Optional[PlanDiff] = None
    cost: dict[str, float] = Field(default_factory=lambda: {"credits_delta": 0, "weekly_hours_delta": 0})
    conflicts: list[dict[str, Any]] = Field(default_factory=list)  # {event_ids, kind}
    unsat_core: list[dict[str, str]] = Field(default_factory=list)  # {rule_id, text}
    options: list[dict[str, Any]] = Field(default_factory=list)  # {option_id, label_template, diff}
    reason_codes: list[str] = Field(default_factory=list)
    new_versions: list[dict[str, Any]] = Field(default_factory=list)  # {entity, id, version}
    data: dict[str, Any] = Field(default_factory=dict)  # extension: slot values for the reply, undo info


# ---------------------------------------------------------------- 13. ConfirmationCard
class CardOption(_M):
    option_id: str
    label: str


class ConfirmationCard(Envelope):
    msg_type: Literal["ConfirmationCard"] = "ConfirmationCard"
    card_id: Id = Field(default_factory=lambda: new_id("card"))
    source: Literal["STUDENT", "AGENT"] = "STUDENT"
    tier: Tier
    title: str
    summary_lines: list[str] = Field(default_factory=list)
    diff: Optional[PlanDiff] = None
    options: list[CardOption] = Field(default_factory=list)
    expires_at: ISODateTime
    kind: Literal["CONFIRM", "UNDO", "FOLLOW_UP", "TYPED"] = "CONFIRM"  # extension
    label: Optional[str] = None  # "suggested by your buddy" for AGENT cards


# ---------------------------------------------------------------- 17. Reply
class Reply(Envelope):
    msg_type: Literal["Reply"] = "Reply"
    text: str
    cards: list[ConfirmationCard] = Field(default_factory=list)
    citations: list[dict[str, str]] = Field(default_factory=list)
    return_line: Optional[str] = None


# ---------------------------------------------------------------- 18. ChangeEvent
EventType = Literal["turn.committed", "goal.changed", "priority.reordered", "preferences.changed",
                    "assessment_settings.changed", "override.rejected", "calendar.changed", "event.missed",
                    "evidence.recorded", "plan.committed", "memory.changed", "intent.due",
                    "profile.changed", "onboarding.completed"]  # the last two arrive from onboarding.event (D40)


class ChangeEvent(Envelope):
    msg_type: Literal["ChangeEvent"] = "ChangeEvent"
    event_type: EventType
    payload: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------- 19. AuditRecord
class LLMCallLog(_M):
    call: str
    model: str
    prompt_version: str
    schema_mode: Literal["STRICT", "JSON", "TOOLS"]
    tokens_in: int = 0
    tokens_out: int = 0
    valid_first_try: bool = True
    repairs: int = 0
    fallback: bool = False


class AuditRecord(_M):
    audit_id: Id = Field(default_factory=lambda: new_id("a"))
    at: ISODateTime = Field(default_factory=now_iso)
    student_id: Id
    turn_id: Optional[Id] = None
    actor: Literal["STUDENT", "PANEL", "DIALOGUE", "KERNEL", "PERSONALIZATION", "CRITIC", "SCHEDULER",
                   "EPISODE_WRITER"]
    token_id: Optional[Id] = None
    command: Optional[CommandName] = None
    quote: Optional[QuoteSpan] = None
    tier: Optional[Tier] = None
    gates: list[dict[str, Any]] = Field(default_factory=list)  # {gate, pass, detail}
    debate_id: Optional[Id] = None
    decision_rule: Optional[str] = None
    diff: Optional[PlanDiff] = None
    outcome: Literal["APPLIED", "CARD_SHOWN", "HELD", "REJECTED", "CLARIFIED", "ANSWERED", "FALLBACK"]
    llm_calls: list[LLMCallLog] = Field(default_factory=list)
    detail: dict[str, Any] = Field(default_factory=dict)  # extension: typed transcript, reason codes
    context_trace: Optional[dict[str, Any]] = None  # extension: what the buddy composer saw, used and dropped


# ---------------------------------------------------------------- 4.3 PersonaEntry (main tab)
class Provenance(_M):
    # ONBOARDING: confirmed by the student on onboarding's review screen (D39); evidence_ids holds the report id
    source: Literal["USER_UTTERANCE", "BEHAVIOUR_LOG", "ENGINE_SIGNAL", "LLM_INFERENCE", "PANEL", "STUDENT_CONFIRM",
                    "ONBOARDING"]
    turn_id: Optional[Id] = None
    zone: Optional[Zone] = None
    quote: Optional[str] = None
    quote_verified: bool = False
    evidence_ids: list[str] = Field(default_factory=list)


class PersonaEntry(_M):
    entry_id: Id = Field(default_factory=lambda: new_id("pm"))
    student_id: Id
    kind: EntryKind
    subject_refs: list[KBRef] = Field(default_factory=list)
    value: dict[str, Any] = Field(default_factory=dict)
    text: str
    modality: Optional[Modality] = None
    provenance: Provenance
    confidence: float = Field(ge=0, le=1)
    status: Literal["PROPOSED", "ACTIVE", "FULFILLED", "EXPIRED", "SUPERSEDED", "RETRACTED", "REJECTED"] = "PROPOSED"
    countersign: Optional[dict[str, Any]] = None
    promoted_to: Optional[dict[str, Any]] = None
    retire_rule: Optional[dict[str, Any]] = None
    review_at: Optional[str] = None
    valid_from: ISODateTime = Field(default_factory=now_iso)
    invalid_at: Optional[ISODateTime] = None
    version: int = 1
    supersedes: Optional[Id] = None
    derived_from: list[Id] = Field(default_factory=list)  # RETRACTED cascades along this
    # SCHEDULED_INTENT only (main 7.2)
    trigger: Optional[dict[str, Any]] = None
    on_fire: Optional[str] = None
    execution: Optional[Literal["AUTO", "CONFIRM", "NOTIFY_ONLY"]] = None
    fallback: Optional[str] = None
    idempotency_key: Optional[str] = None
    fire_count: int = 0


# ---------------------------------------------------------------- 20. UtteranceExtraction (LLM)
ExpiryClass = Literal["LASTING", "TODAY", "TOMORROW", "THIS_WEEK", "NEXT_WEEK", "THIS_MONTH", "UNTIL_EXAMS_END",
                      "FOR_NOW"]


class ExtractedFact(_LLM):
    text: str
    kind: Literal["FACT", "PREFERENCE", "CONSTRAINT", "INTENT", "COMMITMENT"]
    quote: str
    modality: Literal["COMMITTED", "PLANNED", "CONSIDERING"]
    # D96: the model judges what the fact is about and how long it holds; code turns the class into a date and
    # checks the key's shape. A newer fact with the same key replaces the older one ("Scored 14/30 in maths" ->
    # "doing fine in maths now", both performance:maths). None when the fact has no clear subject.
    subject_key: Optional[str] = None
    expires: Optional[ExpiryClass] = None
    # a course intent's term as YYYY-ODD or YYYY-EVEN, worked out by the model from CURRENT_TERM; code checks the shape
    term: Optional[str] = None


class UtteranceExtraction(_LLM):
    facts: list[ExtractedFact] = Field(max_length=5)


# ---------------------------------------------------------------- 21. Proposals
class MemoryPatch(Envelope):
    msg_type: Literal["MemoryPatch"] = "MemoryPatch"
    proposal_id: Id = Field(default_factory=lambda: new_id("pr"))
    op: Literal["CREATE", "UPDATE", "RETRACT"]
    entry: PersonaEntry
    basis: list[str] = Field(default_factory=list)


WhyNow = Literal["INTENT_DUE_SOON", "SLOT_MISSING", "CONTRADICTION", "DIVERGENCE", "DRIFT", "CHECK_IN"]
AnswerType = Literal["CHOICE", "DATE", "COURSE", "FREE"]


class FollowUpRequest(Envelope):
    msg_type: Literal["FollowUpRequest"] = "FollowUpRequest"
    question_id: Id = Field(default_factory=lambda: new_id("q"))
    about: str
    why_now: WhyNow
    answer_type: AnswerType
    options: list[str] = Field(default_factory=list)
    display_text: str = Field(max_length=280)
    priority: float = 0.0
    # extensions used by the budget (main 5.3)
    tier_unlocked: int = 2
    urgency: float = 0.0
    entry_confidence: float = 0.5
    status: Literal["PENDING", "ASKED", "ANSWERED", "DECLINED", "IGNORED", "DROPPED", "EXPIRED"] = "PENDING"
    asked_at: Optional[ISODateTime] = None
    declines: int = 0
    proposal_id: Optional[Id] = None  # the debate waiting on this answer (D3 / D7)
    option_commands: dict[str, dict[str, Any]] = Field(default_factory=dict)  # option -> {command, args}


# ---------------------------------------------------------------- 26. ReconcileDecision (LLM)
class ReconcileDecision(_LLM):
    label: Literal["ADD", "UPDATE", "SUPERSEDE", "NOOP"]
    target_index: Optional[int]
    reason: Literal["NEW", "REFINES", "CONTRADICTS", "DUPLICATE"]


# ---------------------------------------------------------------- 27. Episodes
class EpisodeSummary(_LLM):
    summary: str
    cited_turn_ids: list[Id]
    topic_hints: list[str] = Field(max_length=5)

    @field_validator("summary")
    @classmethod
    def _max_80_words(cls, v: str) -> str:
        if len(v.split()) > 80:
            raise ValueError("summary must be at most 80 words")
        return v


class EpisodeRecord(_M):
    episode_id: Id = Field(default_factory=lambda: new_id("ep"))
    student_id: Id
    session_id: Id
    start: ISODateTime
    end: ISODateTime
    topic_refs: list[KBRef] = Field(default_factory=list)
    summary: Optional[str] = None
    decisions: list[dict[str, Any]] = Field(default_factory=list)  # {audit_id, command, outcome}
    outcomes: list[dict[str, Any]] = Field(default_factory=list)  # {kind, id}
    open_loops: list[Id] = Field(default_factory=list)
    affect_summary: str = ""
    embedding_ref: Id = ""
    turn_ids: list[Id] = Field(default_factory=list)  # extension
    topic_hints: list[str] = Field(default_factory=list)  # extension


# ---------------------------------------------------------------- 28. Stored profiles
class SemanticFact(_M):
    fact_id: Id = Field(default_factory=lambda: new_id("sf"))
    student_id: Id
    text: str
    kind: EntryKind
    source_turn_ids: list[Id] = Field(default_factory=list)
    zone: Literal["Z1"] = "Z1"
    persona_entry_id: Optional[Id] = None
    valid_from: ISODateTime = Field(default_factory=now_iso)
    invalid_at: Optional[ISODateTime] = None
    status: Literal["ACTIVE", "SUPERSEDED", "RETRACTED"] = "ACTIVE"
    quote: str = ""  # extension: the source quote shown with every recall
    source_rank: int = 3  # extension: rank in the "wants" precedence order (6.3), lower is stronger
    embedding: Optional[list[float]] = None


class AffectIntentProfile(_M):
    p_by_goal: dict[str, float] = Field(default_factory=dict)
    entropy: float = 0.0
    stability: float = 0.0
    n_eff: float = 0.0
    affect_baseline: float = 0.0
    tracking_on: bool = True
    updated_at: ISODateTime = Field(default_factory=now_iso)


class LearnerProfile(_M):
    learning_rate: dict[str, float] = Field(default_factory=dict)
    plateau_skills: list[Id] = Field(default_factory=list)
    m_person: float = 1.0
    fluency: dict[str, float] = Field(default_factory=dict)
    weak_band: dict[str, Literal["LOW", "MID", "HIGH"]] = Field(default_factory=dict)
    dominant_failure_layer: Optional[Literal["L1", "L2", "L3", "L4", "L5"]] = None
    format_weights: dict[str, float] = Field(default_factory=lambda: {"VIDEO": 1 / 3, "TEXT": 1 / 3,
                                                                       "INTERACTIVE": 1 / 3})
    session_cap_min: int = 60
    best_windows: list[str] = Field(default_factory=list)
    calib_bias: float = 0.0
    computed_at: ISODateTime = Field(default_factory=now_iso)
    disputes: list[dict[str, Any]] = Field(default_factory=list)  # extension: the student's own view (4.11)


# ---------------------------------------------------------------- 29. Panel
class PanelItem(_M):
    ref: Id
    group: Literal["GOALS", "PLANS", "PREFERENCES", "WAITING", "HOW_YOU_LEARN", "SHOWN", "STEADINESS",
                   "CONVERSATIONS"]
    text: str
    quote: Optional[str] = None
    said_on: Optional[ISODateTime] = None
    episode_id: Optional[Id] = None
    status_chip: Literal["CONFIRMED", "WAITING", "DONE", "EXPIRED", "MEASURED"]
    certainty_word: Optional[Literal["sure", "likely", "maybe"]] = None
    promoted_to: Optional[dict[str, Any]] = None
    actions: list[Literal["CONFIRM", "EDIT", "DELETE", "NOT_TRUE", "APPLY", "RECHECK", "DISPUTE", "OPEN"]] = \
        Field(default_factory=list)


class PanelView(_M):
    student_id: Id
    generated_at: ISODateTime = Field(default_factory=now_iso)
    items: list[PanelItem] = Field(default_factory=list)
    affect_tracking_on: bool = True


# ---------------------------------------------------------------- 30. IntentDue
class IntentDue(Envelope):
    msg_type: Literal["IntentDue"] = "IntentDue"
    entry_id: Id
    idempotency_key: str
    trigger_type: Literal["DATE", "EVENT", "CONDITION", "RELATIVE"]
    fired_at: ISODateTime = Field(default_factory=now_iso)


# ---------------------------------------------------------------- 9.2 capability token
class CapabilityToken(_M):
    token_id: Id = Field(default_factory=lambda: new_id("cap"))
    holder: str
    student_id: Id
    allow: list[str] = Field(default_factory=list)
    deny: list[str] = Field(default_factory=list)
    expires_in_s: int = 60
    issued_at: float = 0.0
    budget: dict[str, int] = Field(default_factory=lambda: {"llm_calls": 2, "writes": 10})
    used: dict[str, int] = Field(default_factory=lambda: {"llm_calls": 0, "writes": 0})


LLM_OUTPUT_MODELS = {m.__name__: m for m in (
    GuardLLMOutput, UtteranceExtraction,
    ReconcileDecision, EpisodeSummary)}
