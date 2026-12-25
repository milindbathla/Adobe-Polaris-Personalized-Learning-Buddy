"""In-memory Competency & Prerequisite graph built from the KB JSON files."""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from string import ascii_uppercase
from pathlib import Path
from typing import Any, Iterable, Optional

from .models import (
    Assessment,
    Course,
    GoalProfile,
    Opportunity,
    PracticeItem,
    Resource,
    Skill,
    Teach,
    Topic,
)
from .storage import KnowledgeBase

log = logging.getLogger(__name__)


class GraphIntegrityError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("KB integrity problems:\n  " + "\n  ".join(problems))


# --------------------------------------------------------------------------
# Course code spellings (D115)
_SPELLING = re.compile(r"^([A-Z]{2,5}\d{3})[A-Z]?$")


def resolve_code(code: Any, known: Any) -> Any:
    """``code`` when ``known`` has it; else its other spelling there, with the trailing letter added, dropped or
    swapped: the modular "M" course first (MTH111 -> MTH111M), otherwise the only one (CHE655A -> CHE655). Left as
    written when there is none, or several without an "M": a course is never guessed."""
    m = _SPELLING.match(code) if isinstance(code, str) and code not in known else None
    if not m:
        return code
    stem = m[1]
    if stem + "M" in known:
        return stem + "M"
    others = [k for k in (stem, *(stem + x for x in ascii_uppercase)) if k in known]
    return others[0] if len(others) == 1 else code


def respell_expr(expr: Any, known: Any) -> Any:
    """A prerequisite tree with every course code resolved; the tree's own shape is kept."""
    if isinstance(expr, str):
        return resolve_code(expr, known)
    if isinstance(expr, list):
        return [respell_expr(e, known) for e in expr]
    if isinstance(expr, dict):
        return {op: respell_expr(v, known) for op, v in expr.items()}
    return expr


# --------------------------------------------------------------------------
# Prerequisite expression helpers (AND/OR trees)
# --------------------------------------------------------------------------
def normalize_expr(expr: Any) -> Any:
    """Return ``None`` | ``str`` | ``("AND"|"OR", [children])``."""
    if expr is None or expr == {} or expr == []:
        return None
    if isinstance(expr, str):
        return expr
    if isinstance(expr, list):
        return ("AND", [normalize_expr(e) for e in expr if normalize_expr(e) is not None])
    if isinstance(expr, dict):
        if len(expr) != 1:
            raise ValueError(f"prereq node must have exactly one of AND/OR: {expr!r}")
        op, children = next(iter(expr.items()))
        op = op.upper()
        if op not in ("AND", "OR"):
            raise ValueError(f"unknown prereq operator {op!r}")
        return (op, [normalize_expr(c) for c in children if normalize_expr(c) is not None])
    raise ValueError(f"bad prereq expression {expr!r}")


def expr_codes(expr: Any) -> set[str]:
    expr = normalize_expr(expr) if not isinstance(expr, tuple) else expr
    if expr is None:
        return set()
    if isinstance(expr, str):
        return {expr}
    out: set[str] = set()
    for child in expr[1]:
        out |= expr_codes(child)
    return out


def eval_expr(expr: Any, done: set[str]) -> bool:
    expr = normalize_expr(expr) if not isinstance(expr, tuple) else expr
    if expr is None:
        return True
    if isinstance(expr, str):
        return expr in done
    op, children = expr
    if not children:
        return True
    results = (eval_expr(c, done) for c in children)
    return all(results) if op == "AND" else any(results)


# --------------------------------------------------------------------------
def _crosswalk() -> dict[str, dict[str, float]]:
    import yaml
    path = Path(__file__).resolve().parents[2] / "config" / "skill_crosswalk.yaml"
    try:
        return {str(k): {str(s): float(f) for s, f in (v or {}).items()} for k, v in
                (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).items()}
    except FileNotFoundError:
        return {}


def bridge_course_skills(topics: Any, skills: Any) -> None:
    """A topic teaching a course skill (cs_*) also teaches the goal skills config/skill_crosswalk.yaml links it to,
    at the course skill's weight times the factor. Without it no CS course closed an SDE gap (sk_dsa, sk_algorithms):
    the goal profiles and the course catalogue use different skills. Idempotent: an edge already there is kept."""
    cw = _crosswalk()
    if not cw:
        return
    exact = {k: v for k, v in cw.items() if not k.endswith("*")}
    prefix = [(k[:-1], v) for k, v in cw.items() if k.endswith("*")]
    for t in topics:
        have = {x.skill_id for x in t.teaches}
        add: dict[str, Teach] = {}
        for teach in t.teaches:
            links = exact.get(teach.skill_id) or next((v for pre, v in prefix if teach.skill_id.startswith(pre)), None)
            for sk, f in (links or {}).items():
                if sk in have or sk not in skills:
                    continue
                w = round(teach.weight * f, 4)
                if w > 0 and (sk not in add or add[sk].weight < w):
                    add[sk] = Teach(skill_id=sk, target_level=teach.target_level, weight=w)
        t.teaches.extend(add.values())


@dataclass
class KnowledgeGraph:
    kb: KnowledgeBase
    courses: dict[str, Course] = field(default_factory=dict)
    skills: dict[str, Skill] = field(default_factory=dict)
    topics: dict[str, Topic] = field(default_factory=dict)
    goal_profiles: dict[str, GoalProfile] = field(default_factory=dict)
    resources: dict[str, Resource] = field(default_factory=dict)
    practice: dict[str, PracticeItem] = field(default_factory=dict)
    assessments: dict[str, Assessment] = field(default_factory=dict)
    opportunities: dict[str, Opportunity] = field(default_factory=dict)
    # adjacency + inverted indexes
    prereq_adj: dict[str, set[str]] = field(default_factory=dict)
    dependents: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    topics_by_course: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    topics_by_skill: dict[str, list[tuple[str, Teach]]] = field(default_factory=lambda: defaultdict(list))
    resources_by_topic: dict[str, list[tuple[str, float]]] = field(default_factory=lambda: defaultdict(list))
    practice_by_topic: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    assessments_by_topic: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    problems: list[str] = field(default_factory=list)
    pending_references: list[str] = field(default_factory=list)  # warnings: targets not ingested yet (CLAUDE.md 9.1)
    weekly_sources: Any = None  # weekly_blocks.WeeklySources: practice-set counts and goal resources (D79)

    @property
    def rules(self):
        return self.kb.rules

    @property
    def programme(self):
        """The KB's default programme. Per-student code calls programme_for(profile.programme_id)."""
        return self.kb.structure.programme

    def programme_for(self, programme_id):
        return self.kb.structure.programme_for(programme_id)

    # -- prerequisites -----------------------------------------------------
    def prereqs_satisfied(self, code: str, done: set[str]) -> bool:
        return eval_expr(self.courses[code].prereq_expr, done)

    # -- skill lookups -----------------------------------------------------
    def course_skills(self, code: str) -> dict[str, Teach]:
        """skill_id -> strongest Teach edge among the course's topics."""
        out: dict[str, Teach] = {}
        for tid in self.topics_by_course.get(code, []):
            for t in self.topics[tid].teaches:
                cur = out.get(t.skill_id)
                if cur is None or (t.weight, t.target_level) > (cur.weight, cur.target_level):
                    out[t.skill_id] = t
        return out

    def primary_skill(self, code: str) -> Optional[str]:
        skills = self.course_skills(code)
        if not skills:
            return None
        return sorted(skills.items(), key=lambda kv: (-kv[1].weight, kv[0]))[0][0]

    def topic_skills(self, topic_id: str) -> list[str]:
        t = self.topics.get(topic_id)
        return [x.skill_id for x in t.teaches] if t else []

    def courses_teaching(self, skill_id: str) -> set[str]:
        return {
            self.topics[tid].course_code
            for tid, _ in self.topics_by_skill.get(skill_id, [])
            if self.topics[tid].course_code in self.courses
        }

    def item_topics(self, ref_id: str) -> list[str]:
        if ref_id in self.resources:
            return [c.topic_id for c in self.resources[ref_id].covers]
        if ref_id in self.practice:
            return list(self.practice[ref_id].topic_ids)
        if ref_id in self.assessments:
            return list(self.assessments[ref_id].topic_ids)
        if ref_id in self.courses:
            return list(self.topics_by_course.get(ref_id, []))
        if ref_id.startswith(("pset:", "rev:")):  # a weekly block on a course (D79)
            return list(self.topics_by_course.get(ref_id.split(":", 2)[1], []))
        return []

    def item_skills(self, ref_id: str) -> list[str]:
        if ref_id in self.practice and self.practice[ref_id].skills_evaluated:
            return list(self.practice[ref_id].skills_evaluated)
        if ref_id in self.assessments and self.assessments[ref_id].skills_evaluated:
            return list(self.assessments[ref_id].skills_evaluated)
        if ref_id in self.opportunities:
            return list(self.opportunities[ref_id].skills)
        out: list[str] = []
        for tid in self.item_topics(ref_id):
            for s in self.topic_skills(tid):
                if s not in out:
                    out.append(s)
        return out

    def exists(self, ref_id: str) -> bool:
        if any(ref_id in d for d in (self.courses, self.resources, self.practice, self.assessments,
                                     self.opportunities, self.topics)):
            return True
        from .weekly_blocks import block_ref_exists
        return block_ref_exists(self, ref_id)


class JSONGraphLoader:
    """Builds a :class:`KnowledgeGraph` and checks referential integrity."""

    def load(self, kb: KnowledgeBase, strict: bool = True) -> KnowledgeGraph:
        g = KnowledgeGraph(kb=kb)
        p = g.problems
        _index(g.courses, kb.structure.courses, "code", "course", p)
        _index(g.skills, kb.competency.skills, "id", "skill", p)
        _index(g.topics, kb.competency.topics, "id", "topic", p)
        _index(g.goal_profiles, kb.competency.goal_profiles, "id", "goal profile", p)
        _index(g.resources, kb.content.resources, "id", "resource", p)
        _index(g.practice, kb.content.practice_items, "id", "practice item", p)
        _index(g.assessments, kb.content.assessments, "id", "assessment", p)
        _index(g.opportunities, kb.content.opportunities, "id", "opportunity", p)

        # a requirement naming a code the KB lacks is pointed at its other spelling (never at the course itself)
        for code, c in g.courses.items():
            expr = respell_expr(c.prereq_expr, g.courses)
            anti = [resolve_code(a, g.courses) for a in c.anti_req]
            if expr != c.prereq_expr and code not in expr_codes(expr):
                log.info("course %s: requirement %s read as %s", code, c.prereq_expr, expr)
                c.prereq_expr = expr
            if anti != c.anti_req and code not in anti:
                c.anti_req = anti

        # prerequisite DAG
        for code, c in g.courses.items():
            try:
                refs = expr_codes(c.prereq_expr)
            except ValueError as exc:
                p.append(f"course {code}: {exc}")
                refs = set()
            # the solver assumes every prerequisite exists (strict loading used to guarantee it): a pending one is
            # reported below and kept out of the graph
            g.prereq_adj[code] = {r for r in refs if r in g.courses}
            for r in sorted(refs):
                if r not in g.courses:
                    # a prerequisite course not in the engine KB yet: pending, not an integrity failure (9.1)
                    g.pending_references.append(f"course {code}: missing prerequisite reference {r}")
                    continue
                g.dependents[r].add(code)
            for a in c.anti_req:
                if a not in g.courses:
                    p.append(f"course {code}: missing anti-requisite reference {a}")
        cycle = _find_cycle(g.prereq_adj)
        if cycle:
            p.append("prerequisite cycle: " + " -> ".join(cycle))

        # competency bipartite graph
        bridge_course_skills(g.topics.values(), g.skills)
        for tid, t in g.topics.items():
            if t.course_code is not None:
                if t.course_code not in g.courses:
                    # a course not ingested yet is a pending reference, not an integrity failure (CLAUDE.md 9.1):
                    # the topic still teaches its skills; courses_teaching() already skips courses not in the KB.
                    # Raising here made the whole recommender unusable on a partly seeded database.
                    g.pending_references.append(f"topic {tid}: course {t.course_code} not in the engine KB")
                g.topics_by_course[t.course_code].append(tid)
            for teach in t.teaches:
                if teach.skill_id not in g.skills:
                    p.append(f"topic {tid}: unknown skill {teach.skill_id}")
                g.topics_by_skill[teach.skill_id].append((tid, teach))
            for pt in t.prereq_topics + t.recommended_topics:
                if pt not in g.topics:
                    p.append(f"topic {tid}: unknown prerequisite topic {pt}")
        topic_cycle = _find_cycle({tid: set(t.prereq_topics) | set(t.recommended_topics)
                                   for tid, t in g.topics.items()})
        if topic_cycle:
            p.append("topic prerequisite cycle: " + " -> ".join(topic_cycle))
        for gp in g.goal_profiles.values():
            for req in gp.requirements:
                if req.skill_id not in g.skills:
                    p.append(f"goal profile {gp.id}: unknown skill {req.skill_id}")

        # content indexes
        for rid, r in g.resources.items():
            for cov in r.covers:
                if _check_topic(g, cov.topic_id, f"resource {rid}", p):
                    g.resources_by_topic[cov.topic_id].append((rid, cov.depth))
        for iid, it in g.practice.items():
            for tid in it.topic_ids:
                if _check_topic(g, tid, f"practice {iid}", p):
                    g.practice_by_topic[tid].append(iid)
            _check_skills(g, it.skills_evaluated, f"practice {iid}", p)
        for aid, a in g.assessments.items():
            for tid in a.topic_ids:
                if _check_topic(g, tid, f"assessment {aid}", p):
                    g.assessments_by_topic[tid].append(aid)
            _check_skills(g, a.skills_evaluated, f"assessment {aid}", p)

        if strict and p:
            raise GraphIntegrityError(p)
        return g


def _index(target: dict, items: Iterable, key: str, label: str, problems: list[str]) -> None:
    for it in items:
        k = getattr(it, key)
        if k in target:
            problems.append(f"duplicate {label} id {k}")
        target[k] = it


def _check_topic(g: KnowledgeGraph, tid: str, owner: str, problems: list[str]) -> bool:
    """A topic that is not in the KB is a pending reference (CLAUDE.md 9.1: dangling references are warnings while the
    data is incomplete, e.g. after topics were re-keyed by a re-ingest); the link is skipped. False when dangling."""
    if tid not in g.topics:
        g.pending_references.append(f"{owner}: unknown topic {tid}")
        return False
    return True


def _check_skills(g: KnowledgeGraph, skills: list[str], owner: str, problems: list[str]) -> None:
    for s in skills:
        if s not in g.skills:
            problems.append(f"{owner}: unknown skill {s}")


def _find_cycle(adj: dict[str, set[str]]) -> Optional[list[str]]:
    WHITE, GREY, BLACK = 0, 1, 2
    colour = {n: WHITE for n in adj}
    stack: list[str] = []

    def visit(n: str) -> Optional[list[str]]:
        colour[n] = GREY
        stack.append(n)
        for m in sorted(adj.get(n, ())):
            if m not in colour:
                continue
            if colour[m] == GREY:
                return stack[stack.index(m):] + [m]
            if colour[m] == WHITE:
                found = visit(m)
                if found:
                    return found
        stack.pop()
        colour[n] = BLACK
        return None

    for n in sorted(adj):
        if colour[n] == WHITE:
            found = visit(n)
            if found:
                return found
    return None
