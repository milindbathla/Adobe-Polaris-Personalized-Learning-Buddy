"""The plan as the rulebook sees it: semesters, courses, placements and student facts.

Built from the recommender's KnowledgeGraph, the student Profile and a SemesterPlan (or a hypothetical one for a
what-if). Every value the rules read comes from here; a value that is neither in the data nor a documented default
raises MissingData, so the rule is reported NOT_EVALUATED rather than guessed.

Conventions
  * Semesters: one per plan term, ``sem_no`` counted from the programme start (year n ODD = 2n-1, EVEN = 2n),
    label ``S<sem_no>``, season ``odd`` / ``even``, kind ``regular`` (the recommender plans no summer terms yet).
  * History: completed courses count as taken before every plan semester. Backlogs are ``failed_courses``.
  * Credits are converted to manual units with the KB's ``credit_unit_factor`` (the placeholder KB counts a course
    as ~4 credits where the manual counts 9-12).
  * Course domain: the planned, completed, failed, compulsory and template courses plus everything they reference
    (prerequisites, equivalents). A course outside that closure is neither taken nor required, so it cannot change
    any rule's verdict, and leaving it out keeps evaluation bounded on a 2000-course catalogue.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from ..graph import KnowledgeGraph, normalize_expr
from ..models import (Profile, SemesterPlan, branch_relative, effective_course_type, is_compulsory_for,
                      template_semester_for)
from ..terms import next_term, parse_term, term_key
from .dsl import MissingData
from .loader import Rulebook

PROGRAMME_PREFIXES = (("MSPD", "MSPD"), ("BTECH", "BTech"), ("BT", "BTech"), ("BS", "BS"), ("DUAL", "DualDegree"),
                      ("DD", "DualDegree"), ("DOUBLE", "DoubleMajor"), ("DM", "DoubleMajor"), ("MSC", "MSc"))
REQUIRED_FACTS = ("programme", "batch", "cpi", "parent_dept")


def programme_of(programme_id: str) -> tuple[Optional[str], Optional[str]]:
    head, _, dept = programme_id.upper().partition("_")
    for prefix, name in PROGRAMME_PREFIXES:
        if head == prefix:
            return name, (dept or None)
    return None, (dept or None)


def sem_no_of(current_year: int, current_term: str) -> int:
    return 2 * current_year - (1 if parse_term(current_term)[1] == "ODD" else 0)


def batch_of(current_year: int, current_term: str) -> int:
    year, kind = parse_term(current_term)
    return year - (current_year - 1) if kind == "ODD" else year - current_year


def prereq_groups(expr: Any) -> list[Any]:
    """AND list whose items are a code or a list of alternative codes (an OR group)."""
    e = normalize_expr(expr) if not isinstance(expr, tuple) else expr
    if e is None:
        return []
    if isinstance(e, str):
        return [e]
    op, children = e
    if op == "AND":
        out: list[Any] = []
        for c in children:
            out.extend(prereq_groups(c))
        return out
    alts: list[str] = []
    for c in children:  # OR: flatten nested alternatives into one group
        for g in prereq_groups(c):
            alts.extend(g if isinstance(g, list) else [g])
    return [sorted(set(alts))]


@dataclass
class PlanModel:
    graph: KnowledgeGraph
    profile: Profile
    rulebook: Rulebook
    plan: SemesterPlan
    credit_unit_factor: float = 1.0
    capabilities: frozenset[str] = frozenset()
    extra_facts: dict[str, Any] = field(default_factory=dict)
    # built in __post_init__
    semesters: list[dict[str, Any]] = field(default_factory=list)
    courses: dict[str, dict[str, Any]] = field(default_factory=dict)
    placement: dict[str, int] = field(default_factory=dict)
    history: set[str] = field(default_factory=set)
    term_of: dict[str, str] = field(default_factory=dict)
    facts: dict[str, Any] = field(default_factory=dict)
    assumed: set[str] = field(default_factory=set)
    used_defaults: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self._semesters()
        self._facts()
        self._courses()

    # ---------------------------------------------------------------- build
    def _semesters(self) -> None:
        p = self.profile
        terms = sorted({tp.term for tp in self.plan.terms}, key=term_key)
        base = sem_no_of(p.current_year, p.current_term)
        seq, t, k = {}, p.current_term, 0
        if terms:
            while term_key(t) <= term_key(terms[-1]) and k < 40:
                seq[t] = base + k
                t, k = next_term(t), k + 1
        for i, term in enumerate(terms):
            no = seq.get(term, base)
            self.semesters.append({"index": i, "label": f"S{no}", "kind": "regular",
                                   "season": parse_term(term)[1].lower(), "sem_no": no, "term": term})
            self.term_of[f"S{no}"] = term

    def _facts(self) -> None:
        p = self.profile
        prog, dept = programme_of(p.programme_id)
        derived: dict[str, Any] = {"programme": prog, "parent_dept": dept, "cpi": p.cpi if p.cpi else None,
                                   "batch": batch_of(p.current_year, p.current_term),
                                   "first_plan_semester": sem_no_of(p.current_year, p.current_term),
                                   "failed_courses": sorted(p.backlog_codes)}
        if self.semesters:
            derived["full_plan"] = self.semesters[-1]["sem_no"] >= self.graph.programme_for(p.programme_id).duration_terms
        record = dict((p.model_extra or {}).get("rule_facts") or {})
        defaults = dict(self.rulebook.vocabulary.get("plan_fact_defaults", {}))
        facts = {**defaults, **{k: v for k, v in derived.items() if v is not None}, **record, **self.extra_facts}
        self.used_defaults = {k for k in defaults if k not in record and k not in self.extra_facts
                              and derived.get(k) is None}
        self.facts = facts

    def _course_rec(self, code: str) -> Optional[dict[str, Any]]:
        c = self.graph.courses.get(code)
        if c is None:
            return None
        extra = c.model_extra or {}
        pid = self.profile.programme_id  # the slot and template are the student's programme's (D48)
        offered = [o.lower() for o in c.offered_in]
        if code in (self.profile.current_courses or []):
            # registered this term: the registration is the evidence the course runs now, and outranks an
            # incomplete offering list (S1024: CS201 registered in an even term, listed as odd-only)
            season = str(self.profile.current_term).split("-")[-1].lower()
            offered = sorted(set(offered) | {season})
        return {"id": code, "credits": c.credits * self.credit_unit_factor,
                "category": effective_course_type(c, pid),
                "prereqs": prereq_groups(c.prereq_expr), "offered": offered,
                "slots": [c.timetable_slot] if c.timetable_slot else [], "equivalent_to": list(c.anti_req),
                "minors": list(extra.get("minors", [])), "minor_compulsory": list(extra.get("minor_compulsory", [])),
                "compulsory": is_compulsory_for(c, pid),
                "template_semester": template_semester_for(c, pid),
                "level": int(next((ch for ch in code if ch.isdigit()), "0")) * 100, "dept": c.dept}

    def _courses(self) -> None:
        g = self.graph
        for tp in self.plan.terms:
            idx = next(s["index"] for s in self.semesters if s["term"] == tp.term)
            for sc in tp.courses:
                self.placement[sc.code] = idx
            for oc in tp.open_courses:
                self.placement[oc.resource_id] = idx
                self.courses[oc.resource_id] = {
                    "id": oc.resource_id, "credits": oc.credits * self.credit_unit_factor, "category": "OPEN",
                    "prereqs": [], "offered": ["odd", "even", "summer"], "slots": [], "equivalent_to": [],
                    "minors": [], "minor_compulsory": [], "compulsory": False, "template_semester": 0,
                    "level": 0, "dept": ""}
        self.history = set(self.profile.completed_codes)
        seeds = set(self.placement) | self.history | set(self.profile.backlog_codes)
        pid = self.profile.programme_id
        for code, c in g.courses.items():
            extra = c.model_extra or {}
            if branch_relative(c):  # D48: only this programme's template courses are on its compulsory list
                if template_semester_for(c, pid) or extra.get("minor_compulsory"):
                    seeds.add(code)
            elif c.type == "IC" or extra.get("compulsory") or extra.get("template_semester") or \
                    extra.get("minor_compulsory") or c.type in ("DM", "PG"):
                seeds.add(code)
        todo = sorted(seeds)
        while todo:
            code = todo.pop()
            if code in self.courses:
                continue
            rec = self._course_rec(code)
            if rec is None:
                continue
            self.courses[code] = rec
            refs = list(rec["equivalent_to"])
            for grp in rec["prereqs"]:
                refs.extend(grp if isinstance(grp, list) else [grp])
            todo.extend(r for r in refs if r not in self.courses)

    # ---------------------------------------------------------------- DSL interface
    def lookup(self, name: str) -> Any:
        if name == "courses":
            return [self.courses[k] for k in sorted(self.courses)]
        if name == "semesters":
            return self.semesters
        params = self.rulebook.parameters
        if name in params:
            return params[name]
        durations = self.rulebook.durations
        if name in durations:
            return durations[name]
        prog = self.graph.programme_for(self.profile.programme_id)  # the student's programme, not the first one
        if name == "total_required_credits":
            return prog.total_credits_required * self.credit_unit_factor
        if name in ("categories", "category_min_credits"):
            mins: dict[str, float] = {}
            for slot in prog.slots:
                mins[slot.type] = mins.get(slot.type, 0) + slot.credits * self.credit_unit_factor
            return sorted(mins) if name == "categories" else mins
        if name in self.facts:
            v = self.facts[name]
            if v is None:
                raise MissingData(f"student fact {name!r}")
            if name in self.used_defaults:
                self.assumed.add(name)
            return v
        raise MissingData(f"{name!r} is not in the plan model")

    def attr(self, obj: Any, name: str) -> Any:
        if isinstance(obj, dict) and name in obj:
            return obj[name]
        raise MissingData(f"attribute .{name} of {obj.get('id', obj) if isinstance(obj, dict) else obj!r}")

    @staticmethod
    def _ids(c: Any) -> Iterable[str]:
        if isinstance(c, dict):
            return [c["id"]]
        if isinstance(c, (list, tuple, set)):
            return [str(x["id"] if isinstance(x, dict) else x) for x in c]
        return [str(c)]

    def at(self, c: Any, s: dict[str, Any]) -> bool:
        return any(self.placement.get(i) == s["index"] for i in self._ids(c))

    def before(self, c: Any, s: dict[str, Any]) -> bool:
        return any(i in self.history or (i in self.placement and self.placement[i] < s["index"])
                   for i in self._ids(c))

    def by(self, c: Any, s: dict[str, Any]) -> bool:
        return self.before(c, s) or self.at(c, s)

    def taken(self, c: Any) -> bool:
        return any(i in self.history or i in self.placement for i in self._ids(c))

    # ---------------------------------------------------------------- helpers for explanations
    def load(self, s: dict[str, Any]) -> float:
        return sum(self.courses[c]["credits"] for c, i in self.placement.items()
                   if i == s["index"] and c in self.courses)
