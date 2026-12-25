"""Reactive Replan Orchestrator.

Maps change events to the pipeline stages they invalidate, reruns only those
stages (reusing cached / persisted outputs for the rest), validates, diffs
against the current plan, and commits atomically to plans.json and
calendar.json.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Optional

from .calendar_view import week_label
from .models import GoalInstance, Goals, Plan, WeeklyPlan
from .pipeline import PipelineState, RecommendationEngine
from .plandiff import PlanDiff, compute_plan_diff
from .storage import JSONStore
from .validator import ValidationIssue, ValidationReport
from .terms import planning_profile


def deferred_rules() -> frozenset[str]:
    """Whole-degree rules a first plan may defer (config recommender.first_plan.deferred_rules)."""
    from .models import settings
    fp = settings("first_plan")
    # rule ids, and issue codes (GOAL_COVERAGE_ERROR) for whole-degree checks that carry no rule id
    return frozenset([*(fp.get("deferred_rules") or []), *(fp.get("deferred_codes") or [])])


def _rule_id(issue: ValidationIssue) -> str:
    return str((issue.details or {}).get("rule_id") or issue.ref or "")

STAGES = ("gap", "candidates", "score", "semester", "weekly")
ALL = frozenset(STAGES)

EVENT_STAGES: dict[str, frozenset[str]] = {
    "initial": ALL,
    "priority.reordered": ALL,  # stream weights feed gap, score and both solvers
    "goal.changed": ALL,
    # a pause (or resuming it) is temporary: the weekly plan drops (or regains) the goal, the degree plan stays as
    # it was. Re-solving the semesters on pause pulled other departments' courses in (CHE_SDE_Y1 C5)
    "goal.paused": frozenset({"gap", "candidates", "score", "weekly"}),
    "goal.resumed": frozenset({"gap", "candidates", "score", "weekly"}),
    "profile.changed": ALL,  # grades / backlogs / completed courses
    "skill_set.changed": ALL,  # a course confirmed for a later term: its skills join the set, the plan holds it
    "evidence.recorded": frozenset({"gap", "candidates", "score", "weekly"}),
    "preferences.changed": frozenset({"candidates", "score", "weekly"}),
    "calendar.changed": frozenset({"weekly"}),
    # the student's two separate steps after a goal: plan the courses (no week yet), then schedule the week
    "plan.requested": frozenset({"gap", "candidates", "score", "semester"}),
    "schedule.requested": frozenset({"gap", "weekly"}),
}

TRIGGERS = {
    "initial": "INITIAL", "priority.reordered": "PRIORITY_SWITCH", "goal.changed": "GOAL_CHANGE",
    "goal.paused": "GOAL_PAUSE", "goal.resumed": "GOAL_RESUME",
    "profile.changed": "PROFILE_CHANGE", "skill_set.changed": "SKILL_SET_CHANGE", "evidence.recorded": "EVIDENCE",
    "preferences.changed": "PREFERENCES_CHANGE", "calendar.changed": "CALENDAR_CHANGE",
    "plan.requested": "PLAN_REQUESTED", "schedule.requested": "SCHEDULE_REQUESTED",
}


@dataclass
class ReplanResult:
    event: str
    stages_run: list[str]
    plan: Plan
    diff: PlanDiff
    validation: ValidationReport
    committed: bool
    dropped_candidates: list[tuple[str, str]] = field(default_factory=list)
    calendar_sync: Optional[dict] = None  # set when an external calendar owns the study blocks


class ReplanOrchestrator:
    def __init__(self, store: JSONStore, engine: Optional[RecommendationEngine] = None):
        self.store = store
        self.engine = engine or RecommendationEngine(store)
        self._cache: dict[str, PipelineState] = {}

    def handle(self, student_id: str, event: str, now: datetime, commit: bool = True,
               profile: Optional[Any] = None) -> ReplanResult:
        """``profile`` (dry runs only): plan as if the student's profile were this one, e.g. to preview a course
        add or drop before it is saved. Nothing is stored and the pipeline cache is left as it was."""
        if event not in EVENT_STAGES:
            raise ValueError(f"unknown event {event!r}; expected one of {sorted(EVENT_STAGES)}")
        if profile is not None and commit:
            raise ValueError("a profile override is for previews only (commit=False)")
        eng = self.engine
        st = self.store.load_student(student_id)
        stored = st.skill_set.made_from if st.skill_set else None
        rate_before = len(st.profile.rate_counted)
        preview = profile is not None
        if preview:
            st.profile = profile
        stored_profile = st.profile
        st.profile = planning_profile(st.profile, now.date())  # a term already over: plan from the next one
        cache = PipelineState() if preview else (self._cache.get(student_id) or PipelineState())
        invalid = set(EVENT_STAGES[event])
        current = st.plans.current()
        if cache.semester is None and current is not None and "semester" not in invalid:
            cache.semester = current.semester_plan  # reuse persisted multi-semester plan

        run: list[str] = []
        # each stage reruns if invalidated, or if a downstream stage needs it and it is not cached
        if event == "plan.requested":  # the courses only: the week is built by the next step, a stored one is kept
            cache.weekly = current.weekly_plan if current is not None and current.weekly_plan else WeeklyPlan(week=week_label(now))
        need_weekly = "weekly" in invalid or cache.weekly is None
        if not need_weekly and cache.weekly is not None and cache.weekly.items:
            # a kept week that preps for or pins an event no longer on the calendar (a later term's exams are hidden
            # until that term starts) is built again, or the whole plan fails validation for an item no one can see
            known = eng.calendar_view(st).event_ids()
            need_weekly = any(it.kind in ("prep", "pinned") and it.ref_id not in known for it in cache.weekly.items)
        need_semester = "semester" in invalid or cache.semester is None
        if not need_semester and cache.semester is not None and cache.semester.terms:
            # a reused semester plan must still be about this student's future: one that lists a course completed
            # since, or starts before the current term, would fail validation ("already completed") and make a
            # harmless preferences change look impossible; solve it again instead
            done = st.profile.completed_codes
            need_semester = (cache.semester.terms[0].term != st.profile.current_term or
                             any(c.code in done for tp in cache.semester.terms for c in tp.courses))
        need_score = "score" in invalid or (need_semester and cache.scored is None)
        need_cands = "candidates" in invalid or (need_score and cache.candidates is None)
        need_gap = "gap" in invalid or ((need_cands or need_score or need_semester or need_weekly)
                                        and cache.gap_set is None)
        if need_gap:
            cache.gap_set = eng.stage_gap(st, now)
            run.append("gap")
        if need_cands:
            cache.candidates = eng.stage_candidates(st, cache.gap_set, now)
            run.append("candidates")
        if need_score:
            cache.scored = eng.stage_score(st, cache.gap_set, cache.candidates, now)
            run.append("score")
        if need_semester:
            cache.semester = eng.stage_semester(st, cache.gap_set, cache.scored)
            run.append("semester")
        if need_weekly:
            cache.weekly = eng.stage_weekly(st, now, cache.gap_set)
            run.append("weekly")
        cache.stages_run = run
        if not preview:
            self._cache[student_id] = cache

        plan = Plan(plan_version=st.plans.current_plan_version + 1, created_at=now,
                    trigger=TRIGGERS[event], active_goal_refs=[g.profile_ref for g in st.goals.current()],
                    semester_plan=cache.semester, weekly_plan=cache.weekly, valid_from=now,
                    quiz_suggestions=eng.quiz_suggestions(st, cache.gap_set, now))
        if current is not None and current.scope == "first" and "semester" not in run:
            plan.scope, plan.deferred_rules = "first", current.deferred_rules  # the reused semester plan is still a first plan
        report = eng.validate(plan, st, cache.gap_set, now)
        # Right after onboarding (and until a full degree plan has held once) the plan may be a first plan: the
        # running term and the weekly plan, built from what onboarding knows. Only the configured whole-degree
        # rules may be deferred; any other issue still blocks the commit.
        provisional = event == "initial" or current is None or current.scope == "first"
        if not report.ok and provisional:
            plan, report = self._first_plan(plan, report, st, cache, now) or (plan, report)
        diff = compute_plan_diff(current, plan, eng.graph)

        committed = False
        calendar_sync = None
        if commit and report.ok:
            for p in st.plans.plans:
                if p.invalid_at is None:
                    p.invalid_at = now  # bi-temporal: close the previous version
            st.plans.plans.append(plan)
            st.plans.current_plan_version = plan.plan_version
            self.store.save_plans(student_id, st.plans)
            if len(st.profile.rate_counted) != rate_before:  # the learning rate learnt from newly finished topics (D134)
                # saved on the stored profile: the term roll of planning_profile is not written back
                self.store.save_profile(student_id, stored_profile.model_copy(update={
                    "rate_counted": st.profile.rate_counted, "learning_rate": st.profile.learning_rate}))
            if st.skill_set is not None and st.skill_set.made_from != stored:  # rebuilt: goals, courses or KB changed
                self.store.save_skill_set(student_id, st.skill_set)
            if self.store.calendar_source is not None:  # the Calendar Object, the only calendar (D36)
                calendar_sync = self.store.calendar_source.commit_plan(student_id, plan, now)
            else:
                calendar_sync = {"synced": False, "reason": "no calendar attached"}
            committed = True

        dropped = [(c.cand_id, why) for c, why in cache.candidates.dropped] if cache.candidates else []
        return ReplanResult(event, run, plan, diff, report, committed, dropped, calendar_sync)


    def _first_plan(self, plan: Plan, full: ValidationReport, st, cache: PipelineState, now: datetime
                    ) -> Optional[tuple[Plan, ValidationReport]]:
        """The same plan, every remaining term kept, committed as a first plan when the only issues are the
        configured whole-degree rules; None when any other issue remains (then nothing is committed). The degree
        gaps stay visible as warnings and in ``deferred_rules``; the semester plan is not cut, so later terms can
        still be read and asked about."""
        allowed = deferred_rules()
        deferred = [i for i in full.issues if _rule_id(i) in allowed or i.code in allowed]
        if len(deferred) != len(full.issues):
            return None
        first = plan.model_copy(deep=True)
        report = full
        report.issues = []
        report.warnings = [*report.warnings, *deferred]  # still reported, with their rule and citation
        first.scope = "first"
        first.deferred_rules = sorted({_rule_id(i) or i.code for i in deferred})
        return first, report


class GoalSwitchError(ValueError):
    """The requested goal switch is invalid; nothing was written."""


def switch_primary_goal(store: JSONStore, student_id: str, new_profile_ref: str, new_goal_id: str,
                        target_date: Optional[date], now: datetime) -> bool:
    """Bi-temporal goal switch: close the current primary goal, open a new one.

    Validated against the KB *before* any write, so a hallucinated / mistyped
    template or a bad date can never reach goals.json or the planner.
    """
    kb = store.load_kb()
    templates = {gp.id for gp in kb.competency.goal_profiles}
    if new_profile_ref not in templates:
        raise GoalSwitchError(f"unknown goal template {new_profile_ref!r}; "
                              f"expected one of {sorted(templates)}")
    if not new_goal_id or not new_goal_id.strip():
        raise GoalSwitchError("goal_id must be a non-empty string")
    if target_date is not None and target_date < now.date():
        raise GoalSwitchError(f"target_date {target_date} is in the past (today is {now.date()})")
    st = store.load_student(student_id)
    goals = st.goals
    streams = goals.streams()
    live = [g for g in goals.active_goals if g.invalid_at is None and g.status == "ACTIVE"]
    current = [g for g in live if streams.get(g.goal_id) == "GOAL_PRIMARY"]
    if not current and len(live) == 1:
        current = live  # the student's only goal is the one being replaced, whatever stream it was added on
    same = [g for g in current if g.profile_ref == new_profile_ref]
    if same:
        # "switching" to the goal they already have is a new deadline for it: changed in place, not refused
        for g in same:
            g.target_date = target_date
        store.save_goals(student_id, goals)
        return False
    if any(g.goal_id == new_goal_id for g in goals.active_goals):
        raise GoalSwitchError(f"goal_id {new_goal_id!r} already exists for {student_id}")
    for g in current:
        g.invalid_at = now
        g.status = "REPLACED"
    goals.active_goals.insert(0, GoalInstance(goal_id=new_goal_id, profile_ref=new_profile_ref,
                                              target_date=target_date, status="ACTIVE",
                                              stream="GOAL_PRIMARY", valid_from=now))
    ensure_primary_stream(goals)
    store.save_goals(student_id, goals)
    return True


def ensure_primary_stream(goals: Goals) -> None:
    """A primary goal needs a GOAL_PRIMARY entry in the priority stack, or the solver gives it no weight at all
    (a student who started with no goal has a stack of GRADUATION / CPI / WELLBEING only). It goes first, with the
    stack's highest weight; an existing entry is left where the student put it."""
    from .models import StreamWeight

    if any(sw.stream == "GOAL_PRIMARY" for sw in goals.priority_stack):
        return
    top = max((sw.weight for sw in goals.priority_stack), default=1.0)
    goals.priority_stack.insert(0, StreamWeight(stream="GOAL_PRIMARY", weight=top))
