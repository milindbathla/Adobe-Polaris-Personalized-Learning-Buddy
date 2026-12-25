"""Plan validator: 7 structural checks plus the UG-rulebook verifier.  A plan is committed only if ``report.ok``.

Check 8 (``ug_rulebook``) verifies the semester plan against the compiled UG Manual rules (src/rulebook): a hard
rule violation is a blocking UG_RULE_VIOLATION issue citing the rule and section; a soft rule violation is a
weighted warning (``report.warnings``, ``report.soft_penalty``); rules the data cannot support are listed in
``report.rulebook["coverage"]`` instead of being counted as passes.
"""
from __future__ import annotations

from datetime import datetime
from dataclasses import dataclass, field
from typing import Any, Optional

from .gap import GapSet
from .graph import KnowledgeGraph
from .models import Goals, Mastery, Plan, Preferences, Profile
from .rulebook import RulebookReport, check_plan
from .student_policy import exclusions
from .terms import next_term, term_end_date, term_kind, term_sequence

RULE_ERROR = "RULE_ERROR"
EXISTENCE_ERROR = "EXISTENCE_ERROR"
REDUNDANCY_ERROR = "REDUNDANCY_ERROR"
TIME_REALISM_ERROR = "TIME_REALISM_ERROR"
STUDY_ORDER_ERROR = "STUDY_ORDER_ERROR"
GOAL_COVERAGE_ERROR = "GOAL_COVERAGE_ERROR"
GOAL_SKILL_NO_DATA = "GOAL_SKILL_NO_DATA"  # warning: nothing in the KB teaches the skill yet (RC7)
TRACEABILITY_ERROR = "TRACEABILITY_ERROR"
UG_RULE_VIOLATION = "UG_RULE_VIOLATION"
UG_RULE_WARNING = "UG_RULE_WARNING"


@dataclass
class ValidationIssue:
    code: str
    message: str
    ref: Optional[str] = None
    details: Optional[dict[str, Any]] = None


@dataclass
class ValidationReport:
    issues: list[ValidationIssue] = field(default_factory=list)
    checks_run: list[str] = field(default_factory=list)
    warnings: list[ValidationIssue] = field(default_factory=list)
    rulebook: Optional[dict[str, Any]] = None
    rulebook_report: Optional[RulebookReport] = None

    @property
    def soft_penalty(self) -> float:
        return self.rulebook_report.soft_penalty if self.rulebook_report else 0.0

    @property
    def ok(self) -> bool:
        return not self.issues

    def codes(self) -> set[str]:
        return {i.code for i in self.issues}

    def add(self, code: str, message: str, ref: Optional[str] = None) -> None:
        self.issues.append(ValidationIssue(code, message, ref))


class PlanValidator:
    def __init__(self, graph: KnowledgeGraph):
        self.graph = graph
        self.rules = graph.rules

    def validate(self, plan: Plan, profile: Profile, goals: Goals, mastery: Mastery,
                 gap_set: Optional[GapSet] = None,
                 free_minutes_by_week: Optional[dict[str, int]] = None,
                 calendar_event_ids: Optional[set[str]] = None,
                 preferences: Optional[Preferences] = None,
                 now: Optional[datetime] = None) -> ValidationReport:
        r = ValidationReport()
        for name, fn in (
            ("rule_validity", lambda: self._rules(plan, profile, r)),
            ("entity_existence", lambda: self._existence(plan, r, calendar_event_ids)),
            ("redundancy_guard", lambda: self._redundancy(plan, mastery, r)),
            ("time_realism", lambda: self._time(plan, free_minutes_by_week, r, now)),
            ("study_order", lambda: self._study_order(plan, r)),
            ("goal_coverage", lambda: self._coverage(plan, goals, mastery, r, profile, preferences)),
            ("traceability", lambda: self._trace(plan, r)),
            ("ug_rulebook", lambda: self._rulebook(plan, profile, preferences, r)),
        ):
            fn()
            r.checks_run.append(name)
        return r

    # 1 ----------------------------------------------------------------
    def _rules(self, plan: Plan, profile: Profile, r: ValidationReport) -> None:
        g = self.graph
        done = set(profile.completed_codes)
        seen: set[str] = set()
        for tp in plan.semester_plan.terms:
            cap = profile.credit_cap_overrides.get(tp.term, self.rules.max_credits_per_term)
            credits = sum(c.credits or (g.courses[c.code].credits if c.code in g.courses else 0)
                          for c in tp.courses) + sum(o.credits for o in tp.open_courses)
            if credits > cap:
                r.add(RULE_ERROR, f"{tp.term}: {credits} credits exceeds cap {cap}", tp.term)
            this_term = set()
            slot_owner: dict[str, str] = {}
            for c in tp.courses:
                course = g.courses.get(c.code)
                if course is not None and course.timetable_slot:
                    other = slot_owner.setdefault(course.timetable_slot, c.code)
                    if other != c.code:
                        r.add(RULE_ERROR, f"{tp.term}: {c.code} clashes with {other} "
                                          f"(timetable slot {course.timetable_slot})", c.code)
            for c in tp.courses:
                course = g.courses.get(c.code)
                if course is None:
                    continue  # reported by existence check
                if c.code in done or c.code in seen:
                    r.add(RULE_ERROR, f"{c.code} scheduled more than once / already completed", c.code)
                registered = tp.term == profile.current_term and c.code in (profile.current_courses or [])
                if term_kind(tp.term) not in course.offered_in and not registered:  # a registration is evidence
                    r.add(RULE_ERROR, f"{c.code} not offered in {term_kind(tp.term)} terms", c.code)
                if not g.prereqs_satisfied(c.code, done):
                    r.add(RULE_ERROR, f"{c.code} prerequisites not met before {tp.term}", c.code)
                for a in course.anti_req:
                    if a in done or a in seen or a in {x.code for x in tp.courses}:
                        r.add(RULE_ERROR, f"{c.code} conflicts with anti-requisite {a}", c.code)
                this_term.add(c.code)
            seen |= this_term
            done |= this_term

    # 8 ----------------------------------------------------------------
    def _rulebook(self, plan: Plan, profile: Profile, preferences: Optional[Preferences],
                  r: ValidationReport) -> None:
        if not self.rules.rulebook.enabled:
            return
        rep = check_plan(self.graph, profile, plan.semester_plan, preferences)
        r.rulebook_report = rep
        r.rulebook = {k: v for k, v in rep.to_dict().items() if k != "results"}
        for res in rep.results:
            if res.outcome != "VIOLATED":
                continue
            for w in res.witnesses:
                if w.waived_by:
                    continue
                details = {"rule_id": res.rule_id, "section": res.section, "source": res.source,
                           "rule_text": res.text, "hard": res.hard, "weight": res.weight, "binding": w.binding,
                           "measures": w.measures,
                           "repair": None if w.repair is None else {k: v for k, v in vars(w.repair).items()
                                                                    if v is not None}}
                issue = ValidationIssue(UG_RULE_VIOLATION if res.hard else UG_RULE_WARNING, w.message,
                                        res.rule_id, details)
                (r.issues if res.hard else r.warnings).append(issue)

    # 2 ----------------------------------------------------------------
    def _existence(self, plan: Plan, r: ValidationReport, event_ids: Optional[set[str]]) -> None:
        g = self.graph
        for tp in plan.semester_plan.terms:
            for c in tp.courses:
                if c.code not in g.courses:
                    r.add(EXISTENCE_ERROR, f"unknown course code {c.code}", c.code)
            for o in tp.open_courses:
                if o.resource_id not in g.resources:
                    r.add(EXISTENCE_ERROR, f"unknown open course {o.resource_id}", o.resource_id)
        for it in (plan.weekly_plan.items if plan.weekly_plan else []):
            if it.kind in ("prep", "pinned"):
                if event_ids is not None and it.ref_id not in event_ids:
                    r.add(EXISTENCE_ERROR, f"prep item references unknown event {it.ref_id}", it.ref_id)
            elif not g.exists(it.ref_id):
                r.add(EXISTENCE_ERROR, f"unknown resource id {it.ref_id}", it.ref_id)

    # 3 ----------------------------------------------------------------
    def _redundancy(self, plan: Plan, mastery: Mastery, r: ValidationReport) -> None:
        thr = self.rules.mastery_threshold
        for it in (plan.weekly_plan.items if plan.weekly_plan else []):
            if it.kind in ("prep", "opportunity", "pinned", "revision", "goal_resource", "goal_practice", "study", "check") or it.pinned \
                    or it.ref_id.startswith("pset:"):
                # prep, opportunities, the student's own pinned blocks and the blocks of a course the student is
                # taking or of the goal's own resources (D79) are exempt: they are there for the course or the goal
                continue
            skills = it.skill_ids or self.graph.item_skills(it.ref_id)
            topics_failed = any(t in mastery.topics and mastery.topics[t].recent_fail for t in it.topic_ids)
            if skills and not topics_failed and all(mastery.skill(s).p_mastery >= thr for s in skills):
                r.add(REDUNDANCY_ERROR, f"{it.ref_id} targets already-mastered skills {skills}", it.rec_id)

    # 4 ----------------------------------------------------------------
    def _time(self, plan: Plan, free: Optional[dict[str, int]], r: ValidationReport,
              now: Optional[datetime] = None) -> None:
        if not plan.weekly_plan or free is None:
            return
        per_week: dict[str, int] = {}
        for it in plan.weekly_plan.items:
            if it.rec_id.startswith("pinned_"):  # the student's own block: its time is already busy, not part of free
                continue
            if now is not None and it.scheduled_time is not None and \
                    (it.scheduled_time.tzinfo is None) == (now.tzinfo is None) and it.scheduled_time < now:
                # free time is counted from now on (pipeline.free_minutes_by_week), so a block already past is not
                # held against it: "Plan my courses" late in a week reuses that week's plan and was refused with
                # "480 min scheduled > 414 free min" (demo account S5098)
                continue
            per_week[it.week or plan.weekly_plan.week] = per_week.get(it.week or plan.weekly_plan.week, 0) + it.minutes
        for week, minutes in sorted(per_week.items()):
            avail = free.get(week, 0)
            if minutes > avail:
                r.add(TIME_REALISM_ERROR, f"{week}: {minutes} min scheduled > {avail} free min", week)

    # 5 ----------------------------------------------------------------
    def _study_order(self, plan: Plan, r: ValidationReport) -> None:
        """No topic is studied before a topic it needs that the plan also schedules, and every deadline clash the
        scheduler found reaches the student (a warning: the plan is still the best the week allows)."""
        if not plan.weekly_plan:
            return
        g = self.graph
        first: dict[str, Any] = {}
        for it in plan.weekly_plan.items:
            if it.kind == "study" and "RECENT_FAIL_REMEDIATION" not in it.reason_trace.rule_ids:
                for tid in it.topic_ids:
                    first[tid] = min(first.get(tid, it.scheduled_time), it.scheduled_time)
        for tid, at in first.items():
            for p in (g.topics[tid].prereq_topics if tid in g.topics else []):
                if p in first and first[p] > at:
                    r.add(STUDY_ORDER_ERROR, f"{tid} is studied before its prerequisite {p}", tid)
        for w in plan.weekly_plan.per_week:
            for note in w.notes:
                if note.startswith("DEADLINE_CLASH"):
                    r.warnings.append(ValidationIssue("DEADLINE_CLASH", f"{w.week}: {note.split(': ', 1)[1]}", w.week))

    # 6 ----------------------------------------------------------------
    def _coverage(self, plan: Plan, goals: Goals, mastery: Mastery, r: ValidationReport,
                  profile: Optional[Profile] = None, preferences: Optional[Preferences] = None) -> None:
        g = self.graph
        thr = self.rules.mastery_threshold
        excluded = exclusions(preferences).skills  # a skill the student removed is not planned, so not required
        for goal in goals.current():
            gp = g.goal_profiles.get(goal.profile_ref)
            if gp is None and goal.horizon == "short" and goal.skills:
                continue  # the student's own bucket of skills (D129), not a KB profile; it never blocks the plan
            if gp is None:
                r.add(GOAL_COVERAGE_ERROR, f"goal {goal.goal_id} references unknown profile", goal.goal_id)
                continue
            for req in gp.requirements:
                if not req.essential or req.skill_id in excluded:
                    continue
                sm = mastery.skill(req.skill_id)
                if sm.level_estimate >= req.target_level or sm.p_mastery >= thr:
                    continue
                if not self._has_path(plan, req.skill_id, goal.target_date,
                                      profile.completed_codes if profile else set()):
                    if not self._has_material(req.skill_id):
                        # nothing in the KB teaches the skill at all (workbook goals such as t1:G05 Embedded
                        # Systems, nc_* skills): a data gap, not a plan defect. A warning while the data is
                        # incomplete (CLAUDE.md 9.1), so the rest of the first plan still commits (RC7; the
                        # quarantined onboarding chat test, 2026-11-30)
                        r.warnings.append(ValidationIssue(
                            GOAL_SKILL_NO_DATA, f"goal {goal.goal_id}: nothing stored yet that teaches essential "
                            f"skill {req.skill_id}", req.skill_id))
                        continue
                    r.add(GOAL_COVERAGE_ERROR,
                          f"goal {goal.goal_id}: no path for essential skill {req.skill_id} "
                          f"before {goal.target_date}", req.skill_id)

    def _has_material(self, skill_id: str) -> bool:
        """Any course or open resource in the KB that teaches the skill (D79: practice is a course's practice set or
        an open exercise resource, both reached through these; kb.practice_item is not read)."""
        g = self.graph
        return any(skill_id in g.course_skills(code) for code in g.courses) or \
            any(skill_id in g.item_skills(rid) for rid in g.resources)

    def _has_path(self, plan: Plan, skill_id: str, deadline, completed: frozenset | set = frozenset()) -> bool:
        g = self.graph
        for tp in plan.semester_plan.terms:
            if deadline is not None and term_end_date(tp.term) > deadline:
                continue
            for c in tp.courses:
                if skill_id in g.course_skills(c.code):
                    return True
            for o in tp.open_courses:
                if skill_id in g.item_skills(o.resource_id):
                    return True
        # self-study is a path when the plan schedules it, or when no course is left that could teach the skill: its
        # course is already done with mastery still short (thermodynamics after CHE221), or no course teaches it at
        # all (research methods). Without this a goal needing such a skill could never be adopted.
        if plan.weekly_plan and any(skill_id in (it.skill_ids or g.item_skills(it.ref_id))
                                    for it in plan.weekly_plan.items):
            return True
        # A course still "could teach it" only if it can finish before the deadline: offered in a later plan term
        # that ends by then (the first plan term is the running one, its registration is settled). MTH302 (EVEN,
        # after MTH102) can first run in the 2028 even term, which ends after a 15 Feb 2028 target, so the
        # data-science goal from onboarding could never get a first plan although self-study resources exist
        # (the two quarantined onboarding tests; 2026-11-30).
        if plan.semester_plan.terms:
            later = term_sequence(next_term(plan.semester_plan.terms[0].term), 12)
            in_time = {term_kind(t) for t in later if deadline is None or term_end_date(t) <= deadline}
        else:  # no semester plan to place a course in: timing unknown, a teaching course still counts
            in_time = {"ODD", "EVEN"}
        if any(skill_id in g.course_skills(code) and set(g.courses[code].offered_in) & in_time
               for code in g.courses if code not in completed):
            return False
        return any(skill_id in g.item_skills(rid) for rid in g.resources)

    # 7 ----------------------------------------------------------------
    def _trace(self, plan: Plan, r: ValidationReport) -> None:
        for tp in plan.semester_plan.terms:
            for c in tp.courses:
                if not c.why or not c.stream:
                    r.add(TRACEABILITY_ERROR, f"{c.code} in {tp.term} lacks a reason", c.code)
        for it in (plan.weekly_plan.items if plan.weekly_plan else []):
            t = it.reason_trace
            if not t or not t.goal_id or not t.gap_skill or t.rule_ids is None:
                r.add(TRACEABILITY_ERROR, f"{it.rec_id} has an incomplete reason trace", it.rec_id)
