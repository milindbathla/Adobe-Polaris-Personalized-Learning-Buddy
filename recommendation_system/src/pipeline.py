"""Recommendation pipeline: one function per stage, wired by the engine.

    gap -> candidates -> score -> semester (CP-SAT)
    gap -> weekly (hours per skill, deadline first; D112)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional

from .calendar_view import CalendarView, _dt, parse_study_block_event_id, week_label, week_start
from .candidates import CandidateContext, GuardrailResult, generate_candidates
from .gap import GapSet, GapSetEngine
from .graph import JSONGraphLoader, KnowledgeGraph
from . import skill_set
from .models import Plan, ReasonTrace, SemesterPlan, SkillSet, WeeklyItem, WeeklyPlan
from .rulebook import check_plan
from .scoring import ScoredCandidate, Scorer
from .semester_solver import SemesterSolver
from .storage import JSONStore, StudentState
from .student_policy import excluded_courses, exclusions, filter_gap_set, material_only_instances
from .validator import PlanValidator, ValidationIssue, ValidationReport
from .weekly_scheduler import WeeklyScheduler

HORIZON_WEEKS = 2  # the fallback near weeks; config scheduler.calendar_weeks overrides it


def calendar_weeks() -> int:
    """The near weeks written into the calendar as study blocks."""
    from .models import settings
    return max(1, int(settings("scheduler").get("calendar_weeks") or HORIZON_WEEKS))


def schedule_weeks(goals: Any, now: datetime) -> int:
    """Weeks the study schedule covers: to the main goal's deadline (the primary goal's, else the latest active
    goal's), capped by scheduler.horizon_max_weeks; never fewer than the calendar weeks. A goal with no deadline
    gets the calendar weeks only."""
    from .models import settings
    near = calendar_weeks()
    current = goals.current() if goals is not None else []
    dates = [g.target_date for g in current if g.target_date and g.stream == "GOAL_PRIMARY"] or \
            [g.target_date for g in current if g.target_date]
    if not dates:
        return near
    days = (max(dates) - week_start(now).date()).days
    cap = int(settings("scheduler").get("horizon_max_weeks") or 104)
    return max(near, min(cap, days // 7 + 1))


@dataclass
class PipelineState:
    """Cached stage outputs for one student (used for selective invalidation)."""
    gap_set: Optional[GapSet] = None
    candidates: Optional[GuardrailResult] = None
    scored: Optional[list[ScoredCandidate]] = None
    semester: Optional[SemesterPlan] = None
    weekly: Optional[WeeklyPlan] = None
    stages_run: list[str] = field(default_factory=list)


class RecommendationEngine:
    def __init__(self, store: JSONStore, strict_kb: bool = True):
        self.store = store
        self.kb = store.load_kb()
        self.graph: KnowledgeGraph = JSONGraphLoader().load(self.kb, strict=strict_kb)
        # D79: practice-set counts and goal resources come from KB tables the engine KB does not carry; a store
        # without them (the JSON test store) leaves the weekly blocks to revision and open material
        loader = getattr(store, "weekly_sources", None)
        self.graph.weekly_sources = loader() if callable(loader) else None
        self.gap_engine = GapSetEngine(self.graph)
        self.scorer = Scorer(self.graph.rules)
        self.semester_solver = SemesterSolver(self.graph)
        self.weekly_scheduler = WeeklyScheduler(self.graph)
        self.validator = PlanValidator(self.graph)

    # -- helpers ----------------------------------------------------------
    def calendar_view(self, st: StudentState) -> CalendarView:
        return CalendarView(st.calendar, st.preferences)

    def context(self, st: StudentState, gap_set: GapSet, now: datetime) -> CandidateContext:
        return CandidateContext(graph=self.graph, profile=st.profile, goals=st.goals, mastery=st.mastery,
                                preferences=st.preferences, gap_set=gap_set, now=now,
                                deadlines=self.calendar_view(st).deadlines())

    def weekly_budget_hint(self, st: StudentState, now: datetime) -> float:
        cal = self.calendar_view(st)
        ws = week_start(now)
        return float(cal.free_minutes(max(now, ws), ws + timedelta(days=7)) or 1)

    def free_minutes_by_week(self, st: StudentState, now: datetime) -> dict[str, int]:
        cal = self.calendar_view(st)
        out = {}
        for w in range(schedule_weeks(st.goals, now)):
            ws = week_start(now) + timedelta(days=7 * w)
            out[week_label(ws)] = cal.free_minutes(max(now, ws), ws + timedelta(days=7))
        return out

    # -- stages ------------------------------------------------------------
    def stage_gap(self, st: StudentState, now: Optional[datetime] = None) -> GapSet:
        gaps = self.gap_engine.compute(st.profile, st.goals, st.mastery, now.date() if now else None, st.skill_set)
        # a subject the student excluded ("no maths") is not a gap to close: no material, no remediation for it
        gaps, _ = filter_gap_set(gaps, st.preferences)
        return gaps

    def stage_candidates(self, st: StudentState, gap_set: GapSet, now: datetime) -> GuardrailResult:
        return generate_candidates(self.context(st, gap_set, now))

    def stage_score(self, st: StudentState, gap_set: GapSet, cands: GuardrailResult,
                    now: datetime) -> list[ScoredCandidate]:
        return self.scorer.rank(cands.kept, self.context(st, gap_set, now), self.weekly_budget_hint(st, now))

    def stage_semester(self, st: StudentState, gap_set: GapSet, scored: list[ScoredCandidate]) -> SemesterPlan:
        """Plan, verify, refine (VeriPlan): solve, check the plan against the UG rulebook, turn each hard
        violation's repair into a solver nogood (forbidden course-term pair, tighter term cap, empty term), and
        re-solve, for at most ``rulebook.max_repair_iterations`` solves. Returns the plan with the fewest hard
        violations; the log of every iteration is kept in ``plan.verification``."""
        cfg = self.graph.rules.rulebook
        # sticky rejections, plus electives of a subject the student excluded (required courses are never barred)
        rejected = frozenset(st.preferences.rejected_items) | frozenset(
            excluded_courses(self.graph, st.preferences, st.profile.programme_id))
        # a material-only goal (game design, video editing, ...) adds weekly material; it never picks courses, so
        # the degree plan stays on the programme's track
        material = material_only_instances(st.goals, self.graph)
        if material:
            scored = [s for s in scored if not (s.candidate.kind in ("course", "open_course")
                                                and s.candidate.goal_id in material)]
        # a course the student confirmed for a later term is held there like a pin (D112)
        pins = list((st.profile.model_extra or {}).get("pinned_courses") or [])
        held = {(p.get("code"), p.get("term")) for p in pins}
        pins += [{"code": c.code, "term": c.term} for c in (st.skill_set.confirmed_courses if st.skill_set else [])
                 if (c.code, c.term) not in held]
        profile = st.profile.model_copy(update={"pinned_courses": pins}) if pins else st.profile
        forbidden: set[tuple[str, str]] = set()
        caps: dict[str, int] = {}
        log: list[dict] = []
        best = None  # (hard violation count, iteration, plan, report)
        n = max(1, cfg.max_repair_iterations) if cfg.enabled else 1
        for it in range(1, n + 1):
            res = self.semester_solver.solve(profile, st.goals, scored, gap_set=gap_set, rejected=rejected,
                                             forbidden=frozenset(forbidden), cap_overrides=dict(caps))
            res.plan.solver_status = res.status
            if not cfg.enabled:
                return res.plan
            if not res.feasible and best is not None:
                log.append({"iteration": it, "solver_status": res.status, "hard_violations": None,
                            "stopped": "the repaired model has no solution; keeping the best earlier plan"})
                break
            rep = check_plan(self.graph, profile, res.plan, st.preferences)
            entry = {"iteration": it, "solver_status": res.status,
                     "hard_violations": sorted({r.rule_id for r in rep.hard_violations}),
                     "soft_penalty": rep.soft_penalty, "repairs": []}
            log.append(entry)
            if best is None or len(rep.hard_violations) < best[0]:
                best = (len(rep.hard_violations), it, res.plan, rep)
            if rep.feasible:
                break
            if it == n:
                entry["stopped"] = "iteration budget reached"
                break
            added = []
            terms = self.semester_solver.horizon(profile)
            for rule_id, fix in rep.repairs():
                if fix.kind == "forbid" and (fix.course, fix.term) not in forbidden:
                    forbidden.add((fix.course, fix.term))
                elif fix.kind == "reject":
                    new = {(fix.course, t) for t in terms} - forbidden
                    if not new:
                        continue
                    forbidden |= new
                elif fix.kind in ("cap", "empty_term"):
                    cap = 0 if fix.kind == "empty_term" else fix.cap
                    if caps.get(fix.term, 10 ** 9) <= cap:
                        continue
                    caps[fix.term] = cap
                else:
                    continue
                added.append({"rule_id": rule_id, **{k: v for k, v in vars(fix).items() if v is not None}})
            entry["repairs"] = added
            if not added:
                entry["stopped"] = "violations have no automatic repair"
                break
        _, chosen, plan, rep = best
        plan.verification = {"rulebook_sha256": rep.rulebook_sha256, "verified": rep.feasible,
                             "chosen_iteration": chosen, "iterations": log,
                             "coverage": rep.coverage()["counts"]}
        return plan

    def pinned_items(self, st: StudentState, now: datetime) -> list[WeeklyItem]:
        """Student-edited planner blocks in the horizon, as fixed WeeklyItems.

        The original item (ref, stream, reason trace) is recovered from plans.json via
        the block's event id; time and length come from the calendar (the student's edit).
        """
        cal = self.calendar_view(st)
        end = week_start(now) + timedelta(days=7 * schedule_weeks(st.goals, now))
        by_version = {p.plan_version: p for p in st.plans.plans}
        out: list[WeeklyItem] = []
        for ev in cal.pinned_blocks(now, end):
            start = _dt(ev["start"], cal.tz)
            minutes = int((_dt(ev["end"], cal.tz) - start).total_seconds() // 60)
            parsed = parse_study_block_event_id(ev["event_id"])
            original = None
            if parsed and parsed[1] in by_version and by_version[parsed[1]].weekly_plan:
                original = next((i for i in by_version[parsed[1]].weekly_plan.items
                                 if i.rec_id == parsed[0]), None)
            if original is not None:
                trace = original.reason_trace.model_copy(update={
                    "rule_ids": sorted(set(original.reason_trace.rule_ids) | {"STUDENT_PINNED"})})
                item = original.model_copy(update={"scheduled_time": start, "minutes": minutes,
                                                   "reason_trace": trace})
            else:  # a block with no plan item behind it (the student's own): the weekly scheduler gives it a topic
                links = ev.get("links") or {}
                skills = list(links.get("skill_ids") or [])
                item = WeeklyItem(
                    rec_id=f"pinned_{ev['event_id']}", kind="pinned", ref_id=ev["event_id"],
                    title=ev.get("title", ""), stream="GRADUATION", scheduled_time=start, minutes=minutes,
                    active=True, topic_ids=list(links.get("topic_ids") or []), skill_ids=skills,
                    reason_trace=ReasonTrace(goal_id="STREAM_GRADUATION",
                                             gap_skill=skills[0] if skills else "untracked",
                                             rule_ids=["STUDENT_PINNED"] + (
                                                 [f"COURSE:{links['course_code']}"] if links.get("course_code")
                                                 else [])))
            out.append(item.model_copy(update={"pinned": True, "event_id": ev["event_id"],
                                               "week": week_label(start)}))
        return out

    def quiz_suggestions(self, st: StudentState, gap_set: GapSet, now: datetime) -> list[dict]:
        """Quizzes to suggest next to the plan (D79); practice results only order them."""
        from .weekly_blocks import quiz_suggestions
        signals_of = getattr(self.store, "practice_signals", None)
        signals = signals_of(st.profile.student_id) if callable(signals_of) else {}
        return quiz_suggestions(self.context(st, gap_set, now), signals)

    def skill_object(self, st: StudentState) -> SkillSet:
        """The stored skill object (D112), rebuilt only when what it is made of changed: goals, courses taken or
        confirmed, the KB's topics. Set on ``st`` so a committed replan saves it."""
        if st.skill_set is None or st.skill_set.made_from != skill_set.made_from(self.graph, st.profile, st.goals,
                                                                                  st.skill_set):
            st.skill_set = skill_set.build(self.graph, st.profile, st.goals, st.skill_set)
        return st.skill_set

    def topic_plan(self, st: StudentState, now: datetime) -> skill_set.TopicPlan:
        """How much each topic still needs and by when, from today's mastery and the study blocks marked done."""
        cal = self.calendar_view(st)
        doc, done = self.skill_object(st), cal.done_study_minutes()
        skill_set.learn(self.graph, doc, st.profile, st.mastery, done)  # D134: saved by a committed replan
        return skill_set.plan(self.graph, doc, st.mastery, now,
                              self.weekly_scheduler.typical_minutes(cal, now, calendar_weeks()), done,
                              st.profile.learning_rate, exclusions(st.preferences).skills)

    def stage_weekly(self, st: StudentState, now: datetime, gap_set: GapSet) -> WeeklyPlan:
        """Study blocks from the skill object's topics (D112); the scored material is not used here. The one gate
        for scheduling: with no study hours given nothing is scheduled (the semester plan does not need them)."""
        if st.preferences.hours_per_week is None:
            return WeeklyPlan(week=week_label(week_start(now)))
        weekly = self.weekly_scheduler.schedule(self.calendar_view(st), st.profile, st.goals, now,
                                                weeks=schedule_weeks(st.goals, now), pinned=self.pinned_items(st, now),
                                                preferences=st.preferences, topic_plan=self.topic_plan(st, now),
                                                mastery=st.mastery, gap_set=gap_set)
        weekly.calendar_weeks = weekly.horizon_weeks[:calendar_weeks()]
        return weekly

    def validate(self, plan: Plan, st: StudentState, gap_set: GapSet, now: datetime) -> ValidationReport:
        report = self._validate_once(plan, st, gap_set, now)
        # Item-level repair: a weekly item with an incomplete reason trace is one bad block, not a bad plan. It is
        # dropped (and listed in plan.dropped_items) and the rest re-validated. Before this, one revision block
        # without a gap skill refused every exam-week replan, so "pause my goal" failed (CHE_SDE_Y1, C-A).
        bad = {i.ref for i in report.issues if i.code == "TRACEABILITY_ERROR" and i.ref}
        items = plan.weekly_plan.items if plan.weekly_plan else []
        drop = [it for it in items if it.rec_id in bad]
        if drop:
            plan.weekly_plan.items = [it for it in items if it.rec_id not in bad]
            prev = list(getattr(plan, "dropped_items", None) or [])
            plan.dropped_items = prev + [{"rec_id": it.rec_id, "title": it.title, "reason": "incomplete reason trace"}
                                         for it in drop]
            report = self._validate_once(plan, st, gap_set, now)
        # a backlog or current course the KB cannot plan for is said, not dropped silently
        report.warnings += [ValidationIssue(w.split(":")[0], w) for w in self.gap_engine.warnings]
        return report

    def _validate_once(self, plan: Plan, st: StudentState, gap_set: GapSet, now: datetime) -> ValidationReport:
        return self.validator.validate(plan, st.profile, st.goals, st.mastery, gap_set,
                                       free_minutes_by_week=self.free_minutes_by_week(st, now),
                                       calendar_event_ids=self.calendar_view(st).event_ids(),
                                       preferences=st.preferences, now=now)

    # -- one-shot convenience ---------------------------------------------
    def build_plan(self, student_id: str, now: datetime, trigger: str = "MANUAL") -> tuple[Plan, ValidationReport]:
        st = self.store.load_student(student_id)
        gap_set = self.stage_gap(st, now)
        cands = self.stage_candidates(st, gap_set, now)
        scored = self.stage_score(st, gap_set, cands, now)
        plan = Plan(plan_version=st.plans.current_plan_version + 1, created_at=now, trigger=trigger,
                    active_goal_refs=[g.profile_ref for g in st.goals.current()],
                    semester_plan=self.stage_semester(st, gap_set, scored),
                    weekly_plan=self.stage_weekly(st, now, gap_set), valid_from=now,
                    quiz_suggestions=self.quiz_suggestions(st, gap_set, now))
        return plan, self.validate(plan, st, gap_set, now)
