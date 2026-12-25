"""Pydantic schema models for the Knowledge Base, student state and plans.

All models allow extra fields so the JSON files can carry fields owned by
other modules (e.g. the Calendar Object) without breaking validation.
"""
from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

_THRESHOLDS = Path(__file__).resolve().parents[2] / "config" / "thresholds.yaml"


@lru_cache(maxsize=None)
def settings(*path: str) -> dict[str, Any]:
    """``recommender.<path>`` from config/thresholds.yaml (CLAUDE.md 5); {} when absent."""
    try:
        cfg = yaml.safe_load(_THRESHOLDS.read_text(encoding="utf-8")) or {}
    except OSError:
        cfg = {}
    for k in ("recommender", *path):
        cfg = (cfg or {}).get(k) or {}
    return cfg

GOAL_STREAMS = ("GOAL_PRIMARY", "GOAL_SECONDARY")
# student-facing format groups -> the formats items carry here (resources: VIDEO / READING; practice: CODE /
# PROBLEM_SET; assessments: QUIZ / MOCK_TEST). Preferences store weights under the item formats.
FORMAT_GROUPS = {"VIDEO": ("VIDEO",), "TEXT": ("READING",), "INTERACTIVE": ("CODE", "PROBLEM_SET", "QUIZ", "MOCK_TEST")}
UNCHOSEN_FORMAT_WEIGHT = 0.2  # a format the student did not pick stays possible, just less likely
EXPLORE_STREAM = "EXPLORE"   # short samples of each career goal for a student who has none yet
EXPLORE_DEFAULT_WEIGHT = 0.3
ACTIVE_KINDS = frozenset({"practice", "assessment", "prep", "revision", "goal_practice"})


LEVELS = 4  # every KB skill has 4 levels (Skill.levels)


class _Model(BaseModel):
    model_config = ConfigDict(extra="allow")


# --------------------------------------------------------------------------
# Knowledge Base: structure.json
# --------------------------------------------------------------------------
class Slot(_Model):
    id: str
    type: str
    credits: int


class Programme(_Model):
    id: str
    name: str
    total_credits_required: int
    duration_terms: int = 8
    slots: list[Slot] = Field(default_factory=list)


class Course(_Model):
    code: str
    title: str
    dept: str = ""
    credits: int
    type: str
    offered_in: list[str] = Field(default_factory=lambda: ["ODD", "EVEN"])
    # AND/OR tree: "CODE" | {"AND": [...]} | {"OR": [...]} | [..] (=AND) | None
    prereq_expr: Any = None
    anti_req: list[str] = Field(default_factory=list)
    # institute timetable slot; two courses sharing a slot cannot be taken in the same term
    timetable_slot: Optional[str] = None


# --------------------------------------------------------------------------
# Branch-relative slot types (KB_COURSE_DC_DE_OE_SOLUTION.md, D48)
# --------------------------------------------------------------------------
# A course's slot depends on the student's programme: CS330 is DC for B.Tech CSE and an open elective for B.Tech
# ChE. Courses loaded by backend/app/ingest/engine_courses.py carry two extra fields for this:
#   template_semesters  {programme_id: semester} where a programme's template places the course;
#   slot_for            {programme_id: slot type} where that programme gives the course a fixed slot (its template
#                       type, DC_ALT, or one of its default DE / OE / HSS pools).
# A course without them (the placeholder and che_bt JSON KBs the suites use) keeps its stored type, so those
# plans are unchanged.
FIXED_TYPES = frozenset({"IC", "HSS", "ESO", "SCHEME"})


def student_dept_of(programme_id: Optional[str]) -> str:
    """'BTECH_CHE' -> 'CHE', 'CHE:BT' -> 'CHE', 'BS_MTH' -> 'MTH'."""
    p = (programme_id or "").upper().strip()
    if ":" in p:
        return p.split(":", 1)[0]
    return p.rsplit("_", 1)[-1] if "_" in p else p


def _programme_keys(programme_id: str) -> tuple[str, ...]:
    d = student_dept_of(programme_id)
    return (programme_id, programme_id.upper(), f"BTECH_{d}", f"BS_{d}", f"{d}:BT", f"{d}:BS")


def _lookup(table: Any, programme_id: Optional[str]) -> Any:
    if not isinstance(table, dict) or not programme_id:
        return None
    for k in _programme_keys(programme_id):
        if k in table:
            return table[k]
    return None


def branch_relative(course: Course) -> bool:
    extra = course.model_extra or {}
    return isinstance(extra.get("template_semesters"), dict) or isinstance(extra.get("slot_for"), dict)


def template_semester_for(course: Course, programme_id: Optional[str] = None) -> int:
    """The semester (1..8) the student's programme template places the course in, 0 when it does not."""
    extra = course.model_extra or {}
    if branch_relative(course):
        return int(_lookup(extra.get("template_semesters"), programme_id) or 0)
    return int(extra.get("template_semester") or 0)


def effective_course_type(course: Course, programme_id: Optional[str] = None) -> str:
    """The slot ('DC', 'DE', 'OE', 'IC', 'HSS', 'ESO', 'SCHEME', 'DC_ALT') the course fills for a student of
    ``programme_id``."""
    if not branch_relative(course) or not programme_id:
        return course.type
    fixed = _lookup((course.model_extra or {}).get("slot_for"), programme_id)
    if fixed:
        return str(fixed)
    if course.type in FIXED_TYPES:
        # an IC / ESO / SCHEME course the programme does not place, in a slot its own template already fills, is an
        # outside course for this student (close_filled_fixed_slots; UPSC journey C-01)
        if any(k in ((course.model_extra or {}).get("closed_for") or ()) for k in _programme_keys(programme_id)):
            return "OE"
        return course.type
    return "DE" if course.dept.upper() == student_dept_of(programme_id) else "OE"


CLOSABLE_TYPES = ("IC", "ESO", "SCHEME")  # HSS is one institute-wide pool and is never closed


def close_filled_fixed_slots(structure: "Structure") -> dict[str, list[str]]:
    """Mark, per programme, the IC / ESO / SCHEME slots its own courses already fill, so that another programme's
    course of that type is an outside course (OE) there instead of a stand-in for a template course.

    On the multi-programme KB a course's fixed type held for every programme: PHY115 (IC for AE / CE / BSBE),
    ESC111M (IC with no template) and HSO201 (ESO for BS_ECO) filled a B.Tech ChE student's IC and ESO quotas, the
    template's MTH113 / MTH114 / ETH111 / PE112 / ESC113 / ESO204 were crowded out and 8.2-COMPULSORY refused every
    plan. A slot stays open (a pool) when the programme's own courses do not reach its credits: CSE's ESO slot is 35
    credits with 26 templated, so the other ESO courses remain ESO for a CSE student.

    A programme's own course is one its template places (template_semesters) or slot_for names. Writes
    ``closed_for`` on the other courses (model extra; idempotent). Returns {programme_id: [closed slot types]}.
    Courses that are not branch-relative (the che_bt / placeholder JSON KBs) are left alone."""
    progs = list(structure.programmes) or [structure.programme]
    fixed = [c for c in structure.courses if c.type in CLOSABLE_TYPES and branch_relative(c)]
    out: dict[str, list[str]] = {}
    for p in progs:
        need = {s.type: s.credits for s in p.slots if s.type in CLOSABLE_TYPES}
        have: dict[str, int] = {}
        own: set[str] = set()
        for c in fixed:
            sf = _lookup((c.model_extra or {}).get("slot_for"), p.id)
            if template_semester_for(c, p.id) or sf:
                own.add(c.code)
                t = str(sf) if sf else c.type
                have[t] = have.get(t, 0) + c.credits
        closed = sorted(t for t, cr in need.items() if cr > 0 and have.get(t, 0) >= cr)
        out[p.id] = closed
        # A SCHEME row is a choice ("SCHEME-1 (9) ELC111/ELC112/ELC113"): when the programme's own SCHEME courses
        # hold more credits than the slot, each is one option of it, not a compulsory course (S5099 was told ELC112
        # and ELC113 were still required after taking ELC111). The slot's credits stay checked by 8.2-CATEGORY-CREDITS.
        if need.get("SCHEME", 0) > 0 and have.get("SCHEME", 0) > need["SCHEME"]:
            for c in fixed:
                if c.code in own and c.type == "SCHEME":
                    extra = c.model_extra if c.model_extra is not None else {}
                    lst = extra.setdefault("scheme_choice_for", [])
                    if p.id not in lst:
                        lst.append(p.id)
        for c in fixed:
            if c.code in own or c.type not in closed:
                continue
            extra = c.model_extra if c.model_extra is not None else {}
            lst = extra.setdefault("closed_for", [])
            if p.id not in lst:
                lst.append(p.id)
    return out


def is_compulsory_for(course: Course, programme_id: Optional[str] = None) -> bool:
    """A template course the programme requires (an elective slot's pool course, a DC_ALT option or one option of a
    SCHEME choice is not; see close_filled_fixed_slots)."""
    if not branch_relative(course):
        extra = course.model_extra or {}
        return bool(extra.get("compulsory", course.type == "IC"))
    if programme_id and programme_id in ((course.model_extra or {}).get("scheme_choice_for") or []):
        return False
    return template_semester_for(course, programme_id) > 0 and \
        effective_course_type(course, programme_id) not in ("DE", "OE", "HSS", "DC_ALT")


def earliest_semester_for(course: Course, programme_id: Optional[str] = None) -> int:
    """The first semester the course may be placed in (0 = no limit). A template course follows its template."""
    extra = course.model_extra or {}
    if branch_relative(course) and template_semester_for(course, programme_id):
        return 0
    return int(extra.get("earliest_semester") or 0)


class MinorGroup(_Model):
    """One group of a minor template: ``compulsory`` (every slot, any one option per slot) or ``choose_n``
    (``n_required`` of the listed slots). A slot's options are alternatives (CS210A or ESO207)."""
    kind: str
    n_required: Optional[int] = None
    credits_required: Optional[int] = None
    slots: list[list[str]] = Field(default_factory=list)


class Minor(_Model):
    """A minor's template, read from the ingested kb.minor / kb.minor_group / kb.minor_course (UG manual 10.4)."""
    id: str
    name: str
    dept: str
    groups: list[MinorGroup] = Field(default_factory=list)
    min_credits: int = 27
    max_credits: int = 36
    apply_semesters: list[int] = Field(default_factory=lambda: [4, 5, 6])

    @property
    def courses(self) -> list[str]:
        return sorted({c for g in self.groups for slot in g.slots for c in slot})


class Structure(_Model):
    programme: Programme                     # the default programme (first by ord); kept for single-programme KBs
    courses: list[Course] = Field(default_factory=list)
    minors: list[Minor] = Field(default_factory=list)
    # every programme the KB holds (kb.programme, D48: 14 UG templates); empty for a single-programme JSON KB
    programmes: list[Programme] = Field(default_factory=list)

    def programme_for(self, programme_id: Optional[str]) -> Programme:
        """The student's own programme (slots, credits, duration, slot schedule); the default one when the KB does
        not hold it. Before this every student was planned on the first programme by ord (B.Tech ChE)."""
        if programme_id:
            if self.programme.id == programme_id:
                return self.programme
            for p in self.programmes:
                if p.id == programme_id:
                    return p
        return self.programme


# --------------------------------------------------------------------------
# Knowledge Base: competency.json
# --------------------------------------------------------------------------
class Skill(_Model):
    id: str
    name: str
    kind: str = "HARD"
    levels: int = 4


class Teach(_Model):
    skill_id: str
    target_level: float
    weight: float = 1.0


class Topic(_Model):
    id: str
    course_code: Optional[str] = None
    title: str
    teaches: list[Teach] = Field(default_factory=list)
    prereq_topics: list[str] = Field(default_factory=list)       # required first (workbook strength 5)
    recommended_topics: list[str] = Field(default_factory=list)  # worth part-doing first (strength 4, D112)
    intro: bool = False
    # hours of study a student with no mastery needs for this topic; data, never estimated in code
    study_hours: float = Field(ge=0)
    # hours to revise it or prepare for an exam or a short-term goal; data as well (D129)
    prep_hours: float = Field(ge=0)


class GoalRequirement(_Model):
    skill_id: str
    target_level: float
    essential: bool = True


class GoalProfile(_Model):
    id: str
    name: str
    requirements: list[GoalRequirement] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class Competency(_Model):
    skills: list[Skill] = Field(default_factory=list)
    topics: list[Topic] = Field(default_factory=list)
    goal_profiles: list[GoalProfile] = Field(default_factory=list)


# --------------------------------------------------------------------------
# Knowledge Base: content.json
# --------------------------------------------------------------------------
class TopicCover(_Model):
    topic_id: str
    depth: float = 1.0


class Resource(_Model):
    id: str
    title: str
    provider: str = ""
    format: str
    duration_min: int
    difficulty: int = 2
    credit_eligible: bool = False
    credits: int = 0
    quality: float = 0.7
    intro: bool = False
    covers: list[TopicCover] = Field(default_factory=list)


class PracticeItem(_Model):
    id: str
    title: str
    type: str = "PROBLEM_SET"
    difficulty: int = 2
    time_limit_s: int = 1800
    quality: float = 0.7
    topic_ids: list[str] = Field(default_factory=list)
    skills_evaluated: list[str] = Field(default_factory=list)


class Assessment(_Model):
    id: str
    title: str
    type: str = "QUIZ"
    duration_min: int = 30
    difficulty: int = 2
    topic_ids: list[str] = Field(default_factory=list)
    skills_evaluated: list[str] = Field(default_factory=list)
    scheduled_time: Optional[datetime] = None


class Opportunity(_Model):
    id: str
    title: str
    kind: str = "HACKATHON"
    date: date
    tags: list[str] = Field(default_factory=list)
    duration_min: int = 60
    skills: list[str] = Field(default_factory=list)


class Content(_Model):
    resources: list[Resource] = Field(default_factory=list)
    practice_items: list[PracticeItem] = Field(default_factory=list)
    assessments: list[Assessment] = Field(default_factory=list)
    opportunities: list[Opportunity] = Field(default_factory=list)


# --------------------------------------------------------------------------
# Knowledge Base: rules.json
# --------------------------------------------------------------------------
class RulebookConfig(_Model):
    """How this KB connects to the UG rulebook (see src/rulebook)."""
    enabled: bool = True
    path: Optional[str] = None               # unused since D35: the rulebook is read from kb.rule
    credit_unit_factor: float = 1.0          # KB credits x factor = UG-manual credits
    capabilities: list[str] = Field(default_factory=list)  # complete_registration | compulsory_list | templates
    max_repair_iterations: int = 3           # VeriPlan refine loop: solve + up to 2 repairs


class Rules(_Model):
    rulebook: RulebookConfig = Field(default_factory=RulebookConfig)
    max_credits_per_term: int = 24
    min_credits_per_term: int  # UG 6.1.5 minimum load, from the programme's rules data (35 real credits)
    max_new_enrollments_per_term_per_stream: int = 1
    mastery_threshold: float = 0.85
    skip_ahead_threshold: float = 0.7
    weak_prereq_threshold: float = 0.6
    max_item_minutes: int = 60
    buffer_fraction: float = 0.0625
    backlog_gap_bonus: float = 2.0
    optional_skill_factor: float = 0.5
    urgency_lead_days: int = 14
    open_course_default_credits: int = 3
    late_goal_value_factor: float = 0.3
    solver_time_limit_s: float = 10.0
    solver_workers: int = 8


# --------------------------------------------------------------------------
# Student state
# --------------------------------------------------------------------------
class CompletedCourse(_Model):
    code: str
    grade: str = ""
    term: str = ""


class Backlog(_Model):
    code: str
    failed_term: str = ""


class Profile(_Model):
    student_id: str
    programme_id: str
    current_year: int
    current_term: str
    cpi: float = 0.0
    completed_courses: list[CompletedCourse] = Field(default_factory=list)
    backlogs: list[Backlog] = Field(default_factory=list)
    current_courses: list[str] = Field(default_factory=list)
    remaining_slot_credits: dict[str, int] = Field(default_factory=dict)
    terms_remaining: Optional[int] = None
    credit_cap_overrides: dict[str, int] = Field(default_factory=dict)
    # learning rate (D134): >1 = faster than the topics' nominal hours. Topics already counted into it, so each counts once
    learning_rate: float = 1.0
    rate_counted: list[str] = Field(default_factory=list)

    @property
    def completed_codes(self) -> set[str]:
        return {c.code for c in self.completed_courses}

    @property
    def backlog_codes(self) -> set[str]:
        return {b.code for b in self.backlogs}


class GoalInstance(_Model):
    goal_id: str
    profile_ref: str
    target_date: Optional[date] = None
    status: str = "ACTIVE"
    stream: Optional[str] = None
    valid_from: Optional[datetime] = None
    invalid_at: Optional[datetime] = None
    # a short-term goal is a bucket of skills the student picked, with a deadline set in the UI; its topics take
    # prep_hours while it is open. Without profile_ref the skills are its own requirements.
    horizon: Literal["long", "short"] = "long"
    skills: list[GoalRequirement] = Field(default_factory=list)
    # True once the student chose which of the goal profile's optional skills to work on (D193): the optional skills
    # they added are in `skills` at full weight and the rest are left out. False (goals set before): every optional
    # skill counts, at the rules' optional_skill_factor.
    optional_chosen: bool = False
    # exam prep for one course: its skills are studied through that course's own topics only. Without it a CHE201
    # quiz pulled every topic in the KB teaching CHE201's skills (CHE331, EE and MBA courses: 101 blocks, S5098)
    course_code: Optional[str] = None


def goal_requirements(gp: Optional[GoalProfile], goal: GoalInstance) -> list[GoalRequirement]:
    """The skills a goal instance works towards: its profile's requirements (only the essential ones once the student
    chose their optional skills) and the instance's own skills."""
    reqs = list(gp.requirements) if gp else []
    if goal.optional_chosen:
        reqs = [r for r in reqs if r.essential]
    return reqs + list(goal.skills)


class StreamWeight(_Model):
    stream: str
    weight: float


class Goals(_Model):
    student_id: str
    active_goals: list[GoalInstance] = Field(default_factory=list)
    priority_stack: list[StreamWeight] = Field(default_factory=list)

    def current(self) -> list[GoalInstance]:
        """Goals that are ACTIVE and not invalidated (bi-temporal filter)."""
        return [g for g in self.active_goals if g.status == "ACTIVE" and g.invalid_at is None]

    def streams(self) -> dict[str, str]:
        """goal_id -> stream (explicit stream, else by order: primary, secondary...)."""
        out: dict[str, str] = {}
        for i, g in enumerate(self.current()):
            out[g.goal_id] = g.stream or (GOAL_STREAMS[0] if i == 0 else GOAL_STREAMS[1])
        return out

    def weight(self, stream: str) -> float:
        for s in self.priority_stack:
            if s.stream == stream:
                return s.weight
        if stream == EXPLORE_STREAM and not self.current():
            return EXPLORE_DEFAULT_WEIGHT  # exploring: no goal yet, so a little time goes to trying goals out
        return 0.0

    def stream_order(self) -> list[str]:
        order = [s.stream for s in self.priority_stack]
        if not self.current() and EXPLORE_STREAM not in order:
            order.append(EXPLORE_STREAM)
        return order


class SkillMastery(_Model):
    """One stored value, ``p_mastery`` (0-1). ``level_estimate`` (0-4, the scale goal targets use) is only that value
    times 4, so a quiz that lowers the value lowers it everywhere."""
    p_mastery: float = 0.0
    has_theory: bool = False
    has_practice: bool = False
    # forgetting, from the assessment engine (bridge): read only by the weekly plan's revision for dated events
    half_life_days: Optional[float] = None
    last_practiced_at: Optional[datetime] = None

    @model_validator(mode="before")
    @classmethod
    def _drop_stored_level(cls, v: Any) -> Any:
        # older documents and callers still carry level_estimate; it is derived now
        return {k: x for k, x in v.items() if k != "level_estimate"} if isinstance(v, dict) else v

    @property
    def level_estimate(self) -> float:
        return round(self.p_mastery * LEVELS, 3)


class TopicMastery(_Model):
    p_mastery: float = 0.0
    in_progress: bool = False
    recent_fail: bool = False


class Evidence(_Model):
    evidence_id: str
    skill_id: Optional[str] = None
    topic_id: Optional[str] = None
    correct: int = 0
    total: int = 0
    recorded_at: Optional[datetime] = None
    valid_from: Optional[datetime] = None
    invalid_at: Optional[datetime] = None


class Mastery(_Model):
    student_id: str
    skills: dict[str, SkillMastery] = Field(default_factory=dict)
    topics: dict[str, TopicMastery] = Field(default_factory=dict)
    evidence: list[Evidence] = Field(default_factory=list)

    def skill(self, skill_id: str) -> SkillMastery:
        return self.skills.get(skill_id) or SkillMastery()


class ConfirmedCourse(_Model):
    """A course the student confirmed they have taken up for a term (usually the next one)."""
    code: str
    term: str
    confirmed_at: Optional[datetime] = None


class SkillEntry(_Model):
    """One skill the student has committed to learn, and why: ``sources`` like goal:g_gate, course:CHE211,
    backlog:CHE213, course:CS201@2027-ODD (confirmed for that term)."""
    skill_id: str
    target_level: float
    sources: list[str] = Field(default_factory=list)
    start: Optional[date] = None                           # None: from now
    due: Optional[date] = None


class TopicEntry(_Model):
    """One topic the commitments need, prerequisites included. Where it came from does not matter downstream: a
    course topic and a goal topic look the same. Hours left and moved dates are worked out when planning."""
    topic_id: str
    study_for: str                                         # the skill it is studied for (its earliest due)
    skills: list[str] = Field(default_factory=list)        # committed skills it teaches (empty: pulled in)
    prereqs: list[str] = Field(default_factory=list)       # topics in this list it needs first
    shares: dict[str, float] = Field(default_factory=dict) # per prereq: the share of it to do first (1: all)
    stream: str
    goal_id: Optional[str] = None
    importance: float = 1.0
    prep: bool = False                                     # planned at prep_hours: short-term goal or exam prep
    start: Optional[date] = None                           # its commitment's own start (None: from now)
    due: Optional[date] = None                             # its commitment's own due date


class SkillSet(_Model):
    """The student's skill object (src/skill_set.py, D112): what they committed to learn. Input: the courses the
    student confirmed for a term (goals and current courses are read from their own documents). Stored with it:
    the committed skills and every topic they need, in prerequisite order. Rebuilt only when what it is made of
    changes (``made_from``: goals, courses, confirmed courses, the KB's topics)."""
    student_id: str
    confirmed_courses: list[ConfirmedCourse] = Field(default_factory=list)
    made_from: Optional[str] = None
    skills: list[SkillEntry] = Field(default_factory=list)
    topics: list[TopicEntry] = Field(default_factory=list)


class StudyWindow(_Model):
    days: list[int]  # 0 = Monday ... 6 = Sunday
    start: str  # "HH:MM"
    end: str


def _default_windows() -> list[StudyWindow]:
    return [
        StudyWindow(days=[0, 1, 2, 3, 4], start="18:00", end="22:00"),
        StudyWindow(days=[5, 6], start="10:00", end="13:00"),
        StudyWindow(days=[5, 6], start="16:00", end="20:00"),
    ]


class Preferences(_Model):
    student_id: str = ""
    timezone: str = "+05:30"
    hours_per_week: Optional[float] = None
    study_windows: list[StudyWindow] = Field(default_factory=_default_windows)
    format_weights: dict[str, float] = Field(default_factory=dict)
    rejected_items: list[str] = Field(default_factory=list)
    # materials the student chose for a topic (swap_material): shown first for it
    preferred_items: list[str] = Field(default_factory=list)
    completed_items: list[str] = Field(default_factory=list)
    max_item_minutes: Optional[int] = None
    # weekly hours per goal: key = a goal profile id, or several joined by "+" for one shared budget
    # ({"g_software_sde": 6, "t1:G17+creative:G10": 13}); the weekly scheduler caps each (exam weeks scale them)
    goal_hours: dict[str, float] = Field(default_factory=dict)
    # subjects the student does not want recommended: names from config recommender.exclusions.subjects
    # ("mathematics"), plus explicit skill ids / department codes. Courses the programme requires stay planned.
    excluded_subjects: list[str] = Field(default_factory=list)
    excluded_skills: list[str] = Field(default_factory=list)
    # skills the student added to their plan themselves: their material is ranked first
    focus_skills: list[str] = Field(default_factory=list)
    excluded_depts: list[str] = Field(default_factory=list)
    # exam weeks: "default" lightens the goal share and books course revision but never scales the hours the student
    # set per goal; "focus_courses" also scales those; "keep_goal_hours" leaves the week as a normal one
    exam_mode: Literal["default", "focus_courses", "keep_goal_hours"] = "default"
    # what the student typed on Profile > Preferences (daily time, intensity, quiz taste, interests, sources...). Kept
    # so the buddy knows them in chat; no planner, scheduler or quiz code reads it, on purpose.
    profile_prefs: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------
# Plans: plans.json
# --------------------------------------------------------------------------
class ReasonTrace(_Model):
    goal_id: Optional[str] = None
    gap_skill: Optional[str] = None
    rule_ids: list[str] = Field(default_factory=list)


class SemesterCourse(_Model):
    code: str
    slot: str
    stream: str
    why: str
    credits: int = 0
    reason_trace: Optional[ReasonTrace] = None


class OpenCourse(_Model):
    resource_id: str
    credit_transfer: bool = False
    stream: str
    credits: int = 0
    why: str = ""
    reason_trace: Optional[ReasonTrace] = None


class TermPlan(_Model):
    term: str
    total_credits: int
    courses: list[SemesterCourse] = Field(default_factory=list)
    open_courses: list[OpenCourse] = Field(default_factory=list)


class SemesterPlan(_Model):
    terms: list[TermPlan] = Field(default_factory=list)
    solver_status: str = ""
    unmet_slot_credits: dict[str, int] = Field(default_factory=dict)
    verification: Optional[dict[str, Any]] = None  # UG-rulebook refine loop log (RecommendationEngine.stage_semester)
    unplaced_pins: list[dict[str, str]] = Field(default_factory=list)  # student pins the plan could not hold


class WeeklyItem(_Model):
    rec_id: str
    kind: str
    ref_id: str
    title: str = ""
    stream: str
    week: str = ""
    scheduled_time: datetime
    minutes: int
    format: str = ""
    active: bool = False
    topic_ids: list[str] = Field(default_factory=list)
    skill_ids: list[str] = Field(default_factory=list)
    score: float = 0.0
    pinned: bool = False  # student-edited block kept as a fixed input
    event_id: Optional[str] = None
    reason_trace: ReasonTrace = Field(default_factory=ReasonTrace)


class WeekSummary(_Model):
    week: str
    free: int
    budget_minutes: dict[str, int] = Field(default_factory=dict)
    scheduled_minutes: int = 0
    active_share: float = 1.0
    goal_hours_factor: float = 1.0
    notes: list[str] = Field(default_factory=list)  # deadline clashes, exam-week changes: said to the student


class WeeklyPlan(_Model):
    week: str
    horizon_weeks: list[str] = Field(default_factory=list)
    # the near weeks of the horizon, written into the calendar as study blocks; the later weeks (to the goal's
    # deadline) are a provisional outline, placed again at every replan
    calendar_weeks: list[str] = Field(default_factory=list)
    budget_minutes: dict[str, int] = Field(default_factory=dict)
    active_share: float = 1.0
    items: list[WeeklyItem] = Field(default_factory=list)
    per_week: list[WeekSummary] = Field(default_factory=list)
    unscheduled: list[str] = Field(default_factory=list)


class Plan(_Model):
    plan_version: int
    created_at: datetime
    trigger: str
    active_goal_refs: list[str] = Field(default_factory=list)
    semester_plan: SemesterPlan = Field(default_factory=SemesterPlan)
    weekly_plan: Optional[WeeklyPlan] = None
    valid_from: Optional[datetime] = None
    invalid_at: Optional[datetime] = None
    # "first": built from the onboarded data only (the running term and the weekly plan); whole-degree rules are
    # deferred (named in deferred_rules) until a later replan solves the full degree. "full": every rule held.
    scope: str = "full"
    deferred_rules: list[str] = Field(default_factory=list)
    # quizzes the recommender suggests (D79): not weekly blocks; an accepted quiz is a fixed calendar event
    quiz_suggestions: list[dict[str, Any]] = Field(default_factory=list)


class PlansFile(_Model):
    student_id: str
    current_plan_version: int = 0
    plans: list[Plan] = Field(default_factory=list)

    def current(self) -> Optional[Plan]:
        for p in self.plans:
            if p.plan_version == self.current_plan_version:
                return p
        return None
