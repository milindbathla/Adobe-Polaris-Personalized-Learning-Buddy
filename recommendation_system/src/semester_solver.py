"""Multi-semester course planner (OR-Tools CP-SAT), horizon = until graduation.

Variables
    x[c, s] = 1  if institute course c is taken in term s
    y[r, s] = 1  if open course r (NPTEL etc.) is taken in term s

Hard constraints: take-once, offering term (ODD/EVEN), credit cap, AND/OR
prerequisite trees (strictly earlier terms), timetable-slot clashes, anti-requisites, backlog
re-registration at the earliest offering, current-term lock, open-course
enrollment cap per term per stream.

Slot fulfilment (DC/DE/OE) is modelled with deficit variables so an
infeasible catalogue still yields a plan that reports what is unmet.

Objectives are solved lexicographically in priority-stack order; each
stage's optimum is frozen as a constraint before the next stage.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

from ortools.sat.python import cp_model

from .gap import GapSet
from .graph import KnowledgeGraph, normalize_expr
from .models import (
    GOAL_STREAMS,
    Goals,
    goal_requirements,
    OpenCourse,
    Profile,
    ReasonTrace,
    SemesterCourse,
    SemesterPlan,
    TermPlan,
    branch_relative,
    earliest_semester_for,
    effective_course_type,
    is_compulsory_for,
    student_dept_of,
    template_semester_for,
    settings,
)
from .scoring import ScoredCandidate
from .terms import term_end_date, term_kind, term_sequence, terms_remaining


def goal_early_settings() -> dict[str, Any]:
    return settings("semester", "goal_early")


def pool_settings() -> dict[str, Any]:
    """Which courses of an institute-wide KB get solver variables (D48)."""
    return settings("semester", "pool")


def _course_level(code: str) -> int:
    digits = "".join(ch for ch in code if ch.isdigit())
    return int(digits[:3]) if digits else 0


def solver_pool(graph: KnowledgeGraph, profile: Profile, programme_id: str, wanted: set[str],
                protected: frozenset[str] = frozenset()) -> set[str]:
    """The courses one solve considers. A KB holding every institute course (D48) would give the CP-SAT model
    thousands of variables that can fill no slot of this student. Kept: the programme's template and default pools,
    the student's own department's electives up to the configured level, the institute-wide categories that fill
    one of the programme's slots, ``wanted`` (goal candidates, history, pins, Minor courses), and every course a
    kept course needs as a prerequisite. A KB without branch-relative courses keeps everything (the suites' KBs)."""
    courses = graph.courses
    if not any(branch_relative(c) for c in courses.values()):
        return set(courses)
    cfg = pool_settings()
    max_level = int(cfg.get("own_dept_max_level", 699))
    slot_types = {sl.type for sl in graph.programme_for(programme_id).slots} | set(profile.remaining_slot_credits)
    dept = student_dept_of(programme_id)
    keep = {c for c in wanted if c in courses}
    for code, c in courses.items():
        if not branch_relative(c):
            keep.add(code)  # a placeholder or derived course: unchanged behaviour
            continue
        extra = c.model_extra or {}
        ty = effective_course_type(c, programme_id)
        if template_semester_for(c, programme_id) or ty == "DC_ALT":
            keep.add(code)
        elif any(k in (extra.get("slot_for") or {}) for k in (programme_id, programme_id.upper())):
            keep.add(code)  # the programme's default DE / OE / HSS pool
        elif ty == "DE" and c.dept.upper() == dept and _course_level(code) <= max_level:
            keep.add(code)
        elif ty == "HSS" and ty in slot_types and cfg.get("include_hss", False):
            keep.add(code)
        elif extra.get("minor_ids") and cfg.get("include_minor_courses", True):
            keep.add(code)  # a Minor's own course, as the derived minor courses were before (journey P11)
    todo = list(keep)
    while todo:  # prerequisite closure
        stack = [courses[todo.pop()].prereq_expr]
        while stack:
            e = stack.pop()
            if isinstance(e, str):
                if e in courses and e not in keep:
                    keep.add(e)
                    todo.append(e)
            elif isinstance(e, dict):
                stack.extend(v for vs in e.values() for v in (vs if isinstance(vs, list) else [vs]))
            elif isinstance(e, (list, tuple)):
                stack.extend(e)
    # Graduate research and seminar courses (7xx / 8xx) and 0-credit courses fill no undergraduate slot. Goal
    # candidates reached the pool through ``wanted`` regardless of level, so ENG799 (PhD Thesis, 0 credits),
    # CHE801 / CHE802 (graduate seminars) and CS801 were planned for a 2nd-year B.Tech student. Kept only when the
    # student already took, registered, failed or pinned the course (``protected``).
    # (Those four carry no template data, so this applies to every course of an institute-wide KB; the suites'
    # KBs returned above.)
    max_planned = int(cfg.get("max_planned_level", 699))
    return {code for code in keep
            if code in protected or (courses[code].credits > 0 and _course_level(code) <= max_planned)}


def remaining_slot_credits(graph: KnowledgeGraph, profile: Profile) -> dict[str, int]:
    """Credits still owed per slot type: the KB programme's slots minus completed courses (failed ones excluded).
    The KB is the one source of truth the rule checker also counts against; seeds no longer carry this figure."""
    pid = profile.programme_id
    need = {sl.type: sl.credits for sl in graph.programme_for(pid).slots}
    for cc in profile.completed_courses:
        c = graph.courses.get(cc.code)
        ty = c and effective_course_type(c, pid)
        if ty in need and cc.grade.upper() != "F":
            need[ty] = max(0, need[ty] - c.credits)
    return need


@dataclass
class SemesterSolverResult:
    plan: SemesterPlan
    status: str
    stage_values: dict[str, float] = field(default_factory=dict)

    @property
    def feasible(self) -> bool:
        return self.status in ("OPTIMAL", "FEASIBLE")


class SemesterSolver:
    def __init__(self, graph: KnowledgeGraph):
        self.graph = graph
        self.rules = graph.rules

    # ------------------------------------------------------------------
    def horizon(self, profile: Profile) -> list[str]:
        n = profile.terms_remaining or terms_remaining(
            profile.current_year, profile.current_term, self.graph.programme_for(profile.programme_id).duration_terms)
        return term_sequence(profile.current_term, n)

    def credit_cap(self, profile: Profile, term: str) -> int:
        return profile.credit_cap_overrides.get(term, self.rules.max_credits_per_term)

    # ------------------------------------------------------------------
    def solve(self, profile: Profile, goals: Goals, scored: list[ScoredCandidate],
              gap_set: Optional[GapSet] = None, rejected: frozenset[str] = frozenset(),
              lock_current_term: bool = True, forbidden: frozenset[tuple[str, str]] = frozenset(),
              cap_overrides: Optional[dict[str, int]] = None) -> SemesterSolverResult:
        """``forbidden`` (course, term) pairs and ``cap_overrides`` (term -> credit cap) are nogoods learned from
        rulebook violations (see RecommendationEngine.stage_semester); a cap override only ever tightens.

        Student pins (``profile.pinned_courses`` [{code, term}]) are hard placements. A pin the model cannot hold
        (course completed, not offered that term, outside the horizon, forbidden) is skipped; if the pins together
        make the plan infeasible, the plan is solved again without them. Either way ``plan.unplaced_pins`` says
        which pins are not in the plan and why, so the caller can tell the student."""
        raw = (profile.model_extra or {}).get("pinned_courses") or []
        pins = [(str(p.get("code")), str(p.get("term"))) for p in raw if p.get("code") and p.get("term")]
        res = self._solve(profile, goals, scored, gap_set, rejected, lock_current_term, forbidden, cap_overrides,
                          pins)
        used_pins = pins
        if pins and not res.feasible:
            used_pins = []
            res = self._solve(profile, goals, scored, gap_set, rejected, lock_current_term, forbidden,
                              cap_overrides, [])
            res.plan.unplaced_pins = [{"code": c, "term": t, "reason": "INFEASIBLE_WITH_PINS"} for c, t in pins]
        early = self._goal_critical(res.plan, goals) if res.feasible else frozenset()
        if early:
            # second pass: the same goal-critical electives, each in the earliest term its own rules allow, before
            # the template's slot semesters are matched. The template puts the open-elective slots in semesters 6-8
            # and is settled before the goal stages, so without this a CS elective for a software goal always
            # landed after the intern season (journey P10). The second pass takes exactly the first pass's courses
            # and open courses, so credits and category totals are unchanged: only the timing moves.
            keep = frozenset(c.code for tp in res.plan.terms for c in tp.courses)
            keep_open = frozenset(o.resource_id for tp in res.plan.terms for o in tp.open_courses)
            res2 = self._solve(profile, goals, scored, gap_set, rejected, lock_current_term, forbidden,
                               cap_overrides, used_pins, early=early, keep=(keep, keep_open))
            if res2.feasible:
                res2.plan.unplaced_pins = res.plan.unplaced_pins
                res2.stage_values = {**res.stage_values, **{f"early:{k}": v for k, v in res2.stage_values.items()}}
                res = res2
        return res

    def _goal_critical(self, plan: SemesterPlan, goals: Goals) -> frozenset[str]:
        """Electives in the plan that teach an essential skill of a current goal (recommender.semester.goal_early
        in config/thresholds.yaml)."""
        cfg = goal_early_settings()
        if not cfg.get("enabled", True):
            return frozenset()
        g = self.graph
        essential = {r.skill_id for gi in goals.current() if gi.profile_ref in g.goal_profiles
                     for r in goal_requirements(g.goal_profiles[gi.profile_ref], gi) if r.essential}
        types, floor = set(cfg.get("types") or ["DE", "OE"]), float(cfg.get("min_weight", 0.3))
        out = set()
        for tp in plan.terms:
            for c in tp.courses:
                if c.slot in types and c.code in g.courses and any(
                        k in essential and t.weight >= floor for k, t in g.course_skills(c.code).items()):
                    out.add(c.code)
        return frozenset(out)

    def _solve(self, profile: Profile, goals: Goals, scored: list[ScoredCandidate],
               gap_set: Optional[GapSet], rejected: frozenset[str], lock_current_term: bool,
               forbidden: frozenset[tuple[str, str]], cap_overrides: Optional[dict[str, int]],
               pins: list[tuple[str, str]], early: frozenset[str] = frozenset(),
               keep: Optional[tuple[frozenset[str], frozenset[str]]] = None) -> SemesterSolverResult:
        g = self.graph
        terms = self.horizon(profile)
        T = range(len(terms))
        done = profile.completed_codes
        gap_set = gap_set or {}
        m = cp_model.CpModel()

        target_dates = {gi.goal_id: gi.target_date for gi in goals.current()}
        course_cands = {s.candidate.ref_id: s for s in scored if s.candidate.kind == "course"}
        open_cands = sorted([s for s in scored if s.candidate.kind == "open_course"],
                            key=lambda s: s.candidate.ref_id)

        # ---- variables --------------------------------------------------
        # semester number of terms[s] is sem0 + s (1-based, the template's numbering)
        sem0 = 2 * profile.current_year - (1 if term_kind(profile.current_term) == "ODD" else 0)
        pid = profile.programme_id
        # the slot each course fills for this student's programme (D48); KBs without branch-relative courses keep
        # each course's stored type
        ty = {code: effective_course_type(c, pid) for code, c in g.courses.items()}
        tsem = {code: template_semester_for(c, pid) for code, c in g.courses.items()}
        wanted = (set(course_cands) | set(done) | set(profile.backlog_codes) | set(profile.current_courses)
                  | {c for c, _ in pins} | set(early) | (set(keep[0]) if keep else set()))
        pool = solver_pool(g, profile, pid, wanted, protected=frozenset(
            set(done) | set(profile.backlog_codes) | set(profile.current_courses) | {c for c, _ in pins}
            | (set(keep[0]) if keep else set())))
        x: dict[tuple[str, int], Any] = {}
        for code in sorted(pool):
            c = g.courses[code]
            if code in done or any(a in done for a in c.anti_req):
                continue
            earliest = earliest_semester_for(c, pid)  # e.g. DE/OE from semester 5
            for s in T:
                if earliest and sem0 + s < earliest and code not in profile.backlog_codes:
                    continue
                # a course the student is registered in this term is a fact, whatever the offering list says
                # (S1024: CS201 is registered in 2027-EVEN but listed as ODD-only, so it vanished from the plan and
                # the OE category minimum failed)
                registered_now = s == 0 and lock_current_term and code in profile.current_courses
                if (term_kind(terms[s]) in c.offered_in or registered_now) and (code, terms[s]) not in forbidden:
                    x[code, s] = m.new_bool_var(f"x[{code},{s}]")
        y: dict[tuple[str, int], Any] = {}
        for sc in open_cands:
            for s in T:
                y[sc.candidate.ref_id, s] = m.new_bool_var(f"y[{sc.candidate.ref_id},{s}]")
        codes = sorted({c for c, _ in x})

        def xs(code):
            return [x[code, s] for s in T if (code, s) in x]

        pinned_codes = {c for c, _ in pins}
        for code in codes:
            m.add(sum(xs(code)) <= 1)
            # sticky rejections apply to electives only (core / backlog / pinned stay)
            if code in rejected and ty[code] != "DC" and code not in profile.backlog_codes \
                    and code not in pinned_codes:
                m.add(sum(xs(code)) == 0)
        # ---- student pins: the course goes in that term ----------------------
        unplaced: list[dict[str, str]] = []
        for code, term in pins:
            s_idx = terms.index(term) if term in terms else None
            if s_idx == 0 and lock_current_term and profile.current_courses and code not in profile.current_courses:
                unplaced.append({"code": code, "term": term, "reason": "CURRENT_TERM_REGISTRATION_CLOSED"})
            elif s_idx is not None and (code, s_idx) in x:
                m.add(x[code, s_idx] == 1)
            else:
                why = ("COMPLETED" if code in done else "OUTSIDE_PLAN_HORIZON" if s_idx is None
                       else "NOT_PLACEABLE_IN_TERM")  # not offered then, forbidden, or blocked by an anti-requisite
                unplaced.append({"code": code, "term": term, "reason": why})
        if keep is not None:  # the goal-early pass: the first pass's selection, re-timed
            for code in codes:
                m.add(sum(xs(code)) == (1 if code in keep[0] else 0))
        for sc in open_cands:
            m.add(sum(y[sc.candidate.ref_id, s] for s in T) <= 1)
            if keep is not None:
                m.add(sum(y[sc.candidate.ref_id, s] for s in T) == (1 if sc.candidate.ref_id in keep[1] else 0))

        # ---- credit caps --------------------------------------------------
        def term_credits(s):
            return (sum(g.courses[c].credits * x[c, s] for c in codes if (c, s) in x)
                    + sum(sc.candidate.credits * y[sc.candidate.ref_id, s] for sc in open_cands))

        for s in T:
            cap = self.credit_cap(profile, terms[s])
            if cap_overrides and terms[s] in cap_overrides:
                cap = min(cap, cap_overrides[terms[s]])
            m.add(term_credits(s) <= cap)

        # ---- prerequisites (AND/OR trees, strictly earlier terms) ----------
        def sat(expr, s):
            if expr is None:
                return 1
            if isinstance(expr, str):
                if expr in done:
                    return 1
                earlier = [x[expr, t] for t in range(s) if (expr, t) in x]
                return sum(earlier) if earlier else 0
            op, children = expr
            vals = [sat(ch, s) for ch in children]
            if op == "AND":
                if any(isinstance(v, int) and v == 0 for v in vals):
                    return 0
                vals = [v for v in vals if not (isinstance(v, int) and v == 1)]
                if not vals:
                    return 1
                b = m.new_bool_var("")
                for v in vals:
                    m.add(b <= v)
                return b
            if any(isinstance(v, int) and v >= 1 for v in vals):
                return 1
            vals = [v for v in vals if not isinstance(v, int)]
            if not vals:
                return 0
            b = m.new_bool_var("")
            m.add(b <= sum(vals))
            return b

        for (code, s), var in sorted(x.items()):
            req = sat(normalize_expr(g.courses[code].prereq_expr), s)
            if isinstance(req, int):
                if req == 0:
                    m.add(var == 0)
            else:
                m.add(var <= req)

        # ---- timetable slots: at most one course per (term, slot) ---------
        by_slot: dict[str, list[str]] = {}
        for code in codes:
            if g.courses[code].timetable_slot:
                by_slot.setdefault(g.courses[code].timetable_slot, []).append(code)
        for slot, members in sorted(by_slot.items()):
            if len(members) < 2:
                continue
            for s in T:
                vs = [x[c, s] for c in members if (c, s) in x]
                if len(vs) > 1:
                    m.add(sum(vs) <= 1)

        # ---- anti-requisites ---------------------------------------------
        for a in codes:
            for b in g.courses[a].anti_req:
                if b in codes and a < b:
                    m.add(sum(xs(a)) + sum(xs(b)) <= 1)

        # ---- backlog re-registration at earliest offering -----------------
        backlog_term: dict[str, int] = {}
        for bl in sorted(profile.backlogs, key=lambda b: b.code):
            first = next((s for s in T if (bl.code, s) in x and not (
                lock_current_term and s == 0 and profile.current_courses
                and bl.code not in profile.current_courses)), None)
            if first is not None:
                m.add(x[bl.code, first] == 1)
                backlog_term[bl.code] = first

        # ---- current-term lock (registration already done) ----------------
        if lock_current_term and profile.current_courses:
            for code in codes:
                if (code, 0) in x:
                    m.add(x[code, 0] == (1 if code in profile.current_courses else 0))

        # ---- open-course enrollment cap per term per stream ---------------
        cap = self.rules.max_new_enrollments_per_term_per_stream
        for stream in sorted({sc.candidate.stream for sc in open_cands}):
            for s in T:
                m.add(sum(y[sc.candidate.ref_id, s] for sc in open_cands
                          if sc.candidate.stream == stream) <= cap)

        # ---- minimum load (UG 6.1.5): soft, so a thin offering list cannot make the plan infeasible ---------
        # every term but the last carries at least min_credits_per_term; the locked current term is as registered
        shortfall = []
        for s in T[:-1]:
            if self.rules.min_credits_per_term and not (s == 0 and lock_current_term):
                short = m.new_int_var(0, self.rules.min_credits_per_term, f"short[{s}]")
                m.add(short >= self.rules.min_credits_per_term - term_credits(s))
                shortfall.append(short)

        # ---- slot fulfilment with deficits --------------------------------
        deficits: dict[str, Any] = {}
        needs = remaining_slot_credits(g, profile)
        for slot_type in sorted(needs):
            need = needs[slot_type]
            got = sum(g.courses[c].credits * v for (c, s), v in x.items() if ty[c] == slot_type)
            if slot_type == "OE":
                got += sum(sc.candidate.credits * y[sc.candidate.ref_id, s]
                           for sc in open_cands for s in T if sc.candidate.credit_eligible)
            d = m.new_int_var(0, max(need, 0), f"deficit[{slot_type}]")
            m.add(d >= need - got)
            deficits[slot_type] = d

        # ---- goal values (deadline aware) ---------------------------------
        def value(sc: ScoredCandidate, s: int, stream: str) -> int:
            c = sc.candidate
            share = 0.0
            total = sum(c.gains.values()) or 1.0
            for k, v in c.gains.items():
                entry = gap_set.get(k)
                share += v * (entry.stream_share(stream) if entry else (1.0 if c.stream == stream else 0.0))
            share /= total
            if share <= 0:
                return 0
            base = max(sc.score, 0.01) * share
            gid = c.goal_id
            td: Optional[date] = target_dates.get(gid) if gid else None
            if td is not None and term_end_date(terms[s]) > td:
                base *= self.rules.late_goal_value_factor
            return int(round(1000 * base))

        goal_streams = [st for st in goals.stream_order() if st in GOAL_STREAMS] or list(GOAL_STREAMS)

        def goal_objective(stream):
            terms_expr = []
            for (code, s), var in x.items():
                sc = course_cands.get(code)
                if sc is None or ty[code] == "DC":
                    continue
                v = value(sc, s, stream)
                if v:
                    terms_expr.append(v * var)
            for sc in open_cands:
                for s in T:
                    v = value(sc, s, stream)
                    if v:
                        terms_expr.append(v * y[sc.candidate.ref_id, s])
            return sum(terms_expr) if terms_expr else 0

        stage_exprs: list[tuple[str, Any, str]] = []  # (name, expr, sense)
        for st in goals.stream_order() or ["GRADUATION", "BACKLOG", *GOAL_STREAMS]:
            if st == "GRADUATION":
                stage_exprs.append((st, sum(deficits.values()), "min"))
            elif st == "BACKLOG" and backlog_term:
                stage_exprs.append((st, sum(s * x[c, s] for c in backlog_term for s in T if (c, s) in x),
                                    "min"))
            elif st in goal_streams:
                stage_exprs.append((st, goal_objective(st), "max"))
            elif st == "WELLBEING":
                peak = m.new_int_var(0, 1000, "peak_load")
                for s in T:
                    m.add(peak >= term_credits(s))
                stage_exprs.append((st, peak, "min"))
        if "GRADUATION" not in {n for n, _, _ in stage_exprs}:
            stage_exprs.insert(0, ("GRADUATION", sum(deficits.values()), "min"))
        # Degree requirements come before any goal. A student whose first goal came through a goal switch has
        # GOAL_PRIMARY at the top of the priority stack (replan.ensure_primary_stream), and solving the goal stage
        # first filled every term with goal electives: CHE201 and CHE453 were never placed, 8.2-COMPULSORY failed
        # and no plan could be saved (demo account S5099). A goal still orders everything after graduation.
        names = [n for n, _, _ in stage_exprs]
        first_goal = next((i for i, n in enumerate(names) if n in goal_streams), None)
        if first_goal is not None and names.index("GRADUATION") > first_goal:
            stage_exprs.insert(first_goal, stage_exprs.pop(names.index("GRADUATION")))
        # every compulsory template course placed somewhere in the horizon (8.2-COMPULSORY): credit deficits alone
        # do not force one when another course of the same slot type could make up its credits
        missing_compulsory = [1 - sum(xs(c)) for c in codes
                              if c not in done and is_compulsory_for(g.courses[c], pid)]
        if missing_compulsory:
            at = next(i for i, (n, _, _) in enumerate(stage_exprs) if n == "GRADUATION")
            stage_exprs.insert(at, ("COMPULSORY", sum(missing_compulsory), "min"))
        if shortfall:
            at = next(i for i, (n, _, _) in enumerate(stage_exprs) if n == "GRADUATION") + 1
            stage_exprs.insert(at, ("MIN_LOAD", sum(shortfall), "min"))
        # template placement, right after graduation: compulsory courses in their template semester, and the
        # template's elective slots (programme.slot_schedule: type -> {semester: count}) filled in the semesters
        # the template gives them. A KB without template data adds nothing here.
        tpl_terms: list[Any] = []
        for (code, s), var in sorted(x.items()):
            ts = tsem[code]
            if ts and abs(sem0 + s - ts):
                tpl_terms.append(abs(sem0 + s - ts) * var)
        schedule = (g.programme_for(profile.programme_id).model_extra or {}).get("slot_schedule") or {}
        for typ in sorted(schedule):
            for sem_key, target in sorted(schedule[typ].items()):
                s = int(sem_key) - sem0
                if s not in T:
                    continue
                cnt = sum(x[c, s] for c in codes if ty[c] == typ and (c, s) in x)
                dev = m.new_int_var(0, 50, f"tpl_dev[{typ},{sem_key}]")
                m.add(dev >= cnt - int(target))
                m.add(dev >= int(target) - cnt)
                tpl_terms.append(dev)
        if tpl_terms:
            at = next(i for i, (n, _, _) in enumerate(stage_exprs) if n == "GRADUATION") + 1
            stage_exprs.insert(at, ("TEMPLATE", sum(tpl_terms), "min"))
        early_terms = [s * x[c, s] for c in sorted(early) for s in T if (c, s) in x]
        if early_terms:
            at = next(i for i, (n, _, _) in enumerate(stage_exprs) if n == "GRADUATION") + 1
            stage_exprs.insert(at, ("GOAL_EARLY", sum(early_terms), "min"))
            # the core courses keep their template semester ahead of that (goal_early: "DC stays where the template
            # puts it"): with CS electives counting for an SDE goal, pulling them early pushed CHE212/213/221/261 a
            # year late
            core_tpl = [abs(sem0 + s - tsem[code]) * var for (code, s), var in sorted(x.items())
                        if tsem[code] and ty[code] not in ("DE", "OE") and abs(sem0 + s - tsem[code])]
            if core_tpl:
                stage_exprs.insert(at, ("TEMPLATE_CORE", sum(core_tpl), "min"))
        # goal relevance: among electives that close no gap, still prefer ones teaching
        # skills of the current goals (e.g. maths electives for GATE even when mastered)
        goal_skills = {r.skill_id for gi in goals.current()
                       if gi.profile_ref in g.goal_profiles
                       for r in goal_requirements(g.goal_profiles[gi.profile_ref], gi)}
        relevance = []
        for (code, s), var in sorted(x.items()):
            if ty[code] == "DC":
                continue
            rel = sum(t.weight for k, t in g.course_skills(code).items() if k in goal_skills)
            if rel > 0:
                relevance.append(int(round(100 * rel)) * var)
        if relevance:
            stage_exprs.append(("GOAL_RELEVANCE", sum(relevance), "max"))
        # tie-breakers: fewest credits, then earliest scheduling, then code order
        all_vars = sorted(x.items()) + sorted(y.items())
        stage_exprs.append(("TOTAL_CREDITS", sum(term_credits(s) for s in T), "min"))
        # rank by the KB's full course list (not this solve's variables): completing a course must not shift
        # every other course's rank, or tied electives swap places on each replan
        rank = {code: i for i, code in enumerate(sorted(g.courses))}
        rank.update({sc.candidate.ref_id: len(rank) + i for i, sc in enumerate(open_cands)})
        stage_exprs.append(("TIEBREAK", sum((s * 1000 + rank.get(ref, 0)) * v for (ref, s), v in all_vars),
                            "min"))
        # TIEBREAK cannot separate swaps (A in term 1 + B in term 2 sums like B in 1 + A in 2), so the solver picked
        # either and tied electives changed terms between replans; this last stage settles swaps the same way
        stage_exprs.append(("SWAP_ORDER", sum(s * rank.get(ref, 0) * v for (ref, s), v in all_vars), "max"))

        solver = cp_model.CpSolver()
        # The tie-break stages fix every objective value before the next stage, so the plan is the same with more
        # threads (checked on 6 students); one thread spent the whole time limit proving the last stage.
        solver.parameters.num_workers = self.rules.solver_workers
        solver.parameters.random_seed = 0
        solver.parameters.max_time_in_seconds = self.rules.solver_time_limit_s
        stage_values: dict[str, float] = {}
        status = cp_model.UNKNOWN
        for name, expr, sense in stage_exprs:
            if isinstance(expr, int):
                continue
            m.clear_objective()
            (m.minimize if sense == "min" else m.maximize)(expr)
            status = solver.solve(m)
            if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                return SemesterSolverResult(SemesterPlan(solver_status=solver.status_name(status)),
                                            solver.status_name(status), stage_values)
            val = int(round(solver.objective_value))
            stage_values[name] = val
            m.add(expr <= val) if sense == "min" else m.add(expr >= val)
            m.clear_hints()
            for _, v in all_vars:
                m.add_hint(v, solver.value(v))

        plan = self._extract(solver, x, y, terms, profile, goals, course_cands, open_cands,
                             deficits, backlog_term, lock_current_term, value, goal_streams, pins)
        plan.unplaced_pins = unplaced
        return SemesterSolverResult(plan, solver.status_name(status), stage_values)

    # ------------------------------------------------------------------
    def _extract(self, solver, x, y, terms, profile, goals, course_cands, open_cands, deficits,
                 backlog_term, lock, value, goal_streams, pins=()) -> SemesterPlan:
        g = self.graph
        plan = SemesterPlan(solver_status="OPTIMAL")
        for s, term in enumerate(terms):
            tp = TermPlan(term=term, total_credits=0)
            for (code, ts), var in sorted(x.items()):
                if ts != s or not solver.value(var):
                    continue
                c = g.courses[code]
                slot = effective_course_type(c, profile.programme_id)
                sc = course_cands.get(code)
                cand = sc.candidate if sc else None
                if code in backlog_term:
                    stream, why, rules = "BACKLOG", f"Backlog re-registration at earliest offering ({term})", ["BACKLOG_REREG"]
                elif lock and s == 0 and code in profile.current_courses:
                    stream, why, rules = "GRADUATION", "Currently enrolled this term", ["CURRENT_TERM_LOCK"]
                elif (code, term) in set(pins):
                    stream, why, rules = "GRADUATION", f"Pinned by the student for {term}", ["STUDENT_PIN"]
                elif slot == "DC":
                    stream, why, rules = "GRADUATION", "Core requirement (DC slot)", ["SLOT_DC"]
                else:
                    best = max(goal_streams, key=lambda st: (value(sc, s, st) if sc else 0, st))
                    if sc and value(sc, s, best) > 0:
                        stream = best
                        gid = cand.goal_id or ""
                        why = f"{slot} elective chosen for goal {gid}: closes gap on {cand.gap_skill}"
                        rules = [f"SLOT_{slot}", "GOAL_ELECTIVE"]
                    else:
                        stream, why, rules = "GRADUATION", f"Fills {slot} slot requirement", [f"SLOT_{slot}"]
                trace = ReasonTrace(goal_id=(cand.goal_id if cand and stream in GOAL_STREAMS
                                             else f"STREAM_{stream}"),
                                    gap_skill=(cand.gap_skill if cand else g.primary_skill(code)),
                                    rule_ids=rules)
                tp.courses.append(SemesterCourse(code=code, slot=slot, stream=stream, why=why,
                                                 credits=c.credits, reason_trace=trace))
                tp.total_credits += c.credits
            for sc in open_cands:
                rid = sc.candidate.ref_id
                if solver.value(y[rid, s]):
                    cand = sc.candidate
                    tp.open_courses.append(OpenCourse(
                        resource_id=rid, credit_transfer=cand.credit_eligible, stream=cand.stream,
                        credits=cand.credits,
                        why=("Credit-transferable open course (OE substitute) for " if cand.credit_eligible
                             else "Open course for ") + f"gap on {cand.gap_skill}",
                        reason_trace=ReasonTrace(goal_id=cand.goal_id or f"STREAM_{cand.stream}",
                                                 gap_skill=cand.gap_skill, rule_ids=list(cand.rule_ids))))
                    tp.total_credits += cand.credits
            plan.terms.append(tp)
        plan.unmet_slot_credits = {k: int(solver.value(v)) for k, v in deficits.items() if solver.value(v)}
        return plan
