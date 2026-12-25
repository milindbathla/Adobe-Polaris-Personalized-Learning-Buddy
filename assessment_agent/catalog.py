"""The skill catalogue: which skills the assessment engine tests, which goals need them, and which courses teach
them (decision D33).

The engine tests the recommender's own skills, so an assessment result is evidence the planner can use directly,
with no translation table:

  sk_*  engine skills (kb.skill)                         kind HARD
  nc_*  non-course skills of the goal workbooks           kind NONCOURSE  (derived, D30)
  cs_*  course skills of the central course -> skill map  kind COURSE     (derived, D33)

They come from the engine KB as PgStore.load_kb returns it (engine tables plus the derived records), so the
recommender and the assessment engine always read the same list. Goals are the engine's goal profiles (79 on the
buddy DB, including the workbook, survey and placement-track goals); a goal's ``target_level`` (0-4) becomes the
assessment's target 1 / 2 / 3, i.e. the Bloom band (low / mid / high) the student must master.

A process holds one catalogue (``install`` / ``get``), like the engine's clock: the service installs the one it
loaded; unit tests install a small one with ``Catalog.from_spec``.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

import yaml

THRESHOLDS = Path(__file__).resolve().parent.parent / "config" / "thresholds.yaml"
FAMILIES = ("code", "quant", "verbal")


@lru_cache(maxsize=1)
def settings() -> dict[str, Any]:
    """``assessment`` from config/thresholds.yaml (CLAUDE.md 5)."""
    return (yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8")) or {}).get("assessment") or {}


@dataclass(frozen=True)
class SkillInfo:
    id: str
    name: str
    kind: str = "HARD"          # HARD | SOFT (engine) | NONCOURSE (workbooks) | COURSE (course skill map)
    family: str = "quant"       # code | quant | verbal: the item formats that suit it

    @property
    def calc_heavy(self) -> bool:
        """Slip default by skill type (doc: 0.05 conceptual, 0.10 calculation-heavy)."""
        return self.family in ("code", "quant")


@dataclass(frozen=True)
class GoalInfo:
    id: str
    name: str
    targets: dict[str, int] = field(default_factory=dict)     # skill -> 1..3
    essential: frozenset[str] = frozenset()


@dataclass
class Catalog:
    skills: dict[str, SkillInfo]
    goals: dict[str, GoalInfo] = field(default_factory=dict)
    prereqs: dict[str, list[str]] = field(default_factory=dict)          # skill -> prerequisite skills
    course_skills: dict[str, list[str]] = field(default_factory=dict)    # course -> skills, strongest first
    topic_skills: dict[str, list[str]] = field(default_factory=dict)     # engine / workbook topic -> skills
    report: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ lookups
    def has(self, skill: Optional[str]) -> bool:
        return bool(skill) and skill in self.skills

    def name(self, skill: str) -> str:
        s = self.skills.get(skill)
        return s.name if s else skill

    def family(self, skill: str) -> str:
        s = self.skills.get(skill)
        return s.family if s else "quant"

    def calc_heavy(self, skill: str) -> bool:
        s = self.skills.get(skill)
        return s.calc_heavy if s else True

    def target(self, goal: str, skill: str) -> int:
        g = self.goals.get(goal)
        return g.targets.get(skill, 0) if g else 0

    def skills_for_course(self, course: str) -> list[str]:
        return list(self.course_skills.get(course, []))

    # ------------------------------------------------------------------ building
    @classmethod
    def from_engine_kb(cls, kb: Any, course_map: Iterable[dict[str, Any]] = (),
                       cfg: Optional[dict[str, Any]] = None) -> "Catalog":
        """``kb``: the engine KnowledgeBase (recommendation_system.src.storage). ``course_map``: rows of
        kb.course_skill_mapping (course_code, skill_id, weight)."""
        cfg = cfg or settings().get("catalogue") or {}
        fam = _family_rules(cfg)
        skills = {s.id: SkillInfo(s.id, s.name, s.kind, _family(s.id, s.name, s.kind, fam))
                  for s in kb.competency.skills}
        bands = list(cfg.get("target_bands") or [1.5, 2.5])
        goals = {}
        for g in kb.competency.goal_profiles:
            targets = {r.skill_id: _band(r.target_level, bands) for r in g.requirements if r.skill_id in skills}
            goals[g.id] = GoalInfo(g.id, g.name, targets,
                                   frozenset(r.skill_id for r in g.requirements if r.essential and r.skill_id in skills))
        topic_skills = {t.id: [x.skill_id for x in sorted(t.teaches, key=lambda x: -x.weight) if x.skill_id in skills]
                        for t in kb.competency.topics}
        # course -> skills: the engine's own topic links first (what the planner uses), then the central map
        weights: dict[str, dict[str, float]] = defaultdict(dict)
        for t in kb.competency.topics:
            if t.course_code:
                for x in t.teaches:
                    if x.skill_id in skills:
                        weights[t.course_code][x.skill_id] = max(weights[t.course_code].get(x.skill_id, 0), 1 + x.weight)
        dropped = 0
        for r in course_map:
            if r["skill_id"] not in skills:
                dropped += 1
                continue
            w = weights[r["course_code"]]
            w[r["skill_id"]] = max(w.get(r["skill_id"], 0.0), float(r.get("weight") or 0.0))
        course_skills = {c: [k for k, _ in sorted(w.items(), key=lambda kv: (-kv[1], kv[0]))]
                         for c, w in weights.items()}
        # skill prerequisites: a topic's prerequisite topics teach the skills its own skills build on
        prereqs: dict[str, set[str]] = defaultdict(set)
        by_id = {t.id: t for t in kb.competency.topics}
        for t in kb.competency.topics:
            for pt in t.prereq_topics:
                for s in topic_skills.get(t.id, []):
                    prereqs[s] |= {p for p in topic_skills.get(pt, []) if p != s and pt in by_id}
        report = {"skills": len(skills), "goals": len(goals), "courses_with_skills": len(course_skills),
                  "course_map_rows_unknown_skill": dropped,
                  "families": {f: sum(1 for s in skills.values() if s.family == f) for f in FAMILIES}}
        return cls(skills, goals, {k: sorted(v) for k, v in prereqs.items() if v}, course_skills, topic_skills,
                   report)

    @classmethod
    def from_spec(cls, skills: dict[str, Any], goals: Optional[dict[str, dict[str, int]]] = None,
                  course_skills: Optional[dict[str, list[str]]] = None,
                  prereqs: Optional[dict[str, list[str]]] = None) -> "Catalog":
        """A small catalogue for tests: ``skills`` = {id: name | (name, family) | (name, family, kind)}."""
        infos = {}
        for sid, v in skills.items():
            name, family, kind = (v, None, None) if isinstance(v, str) else (tuple(v) + (None, None))[:3]
            kind = kind or ("NONCOURSE" if sid.startswith("nc_") else "COURSE" if sid.startswith("cs_") else "HARD")
            family = family or _family(sid, name, kind, _family_rules(settings().get("catalogue") or {}))
            infos[sid] = SkillInfo(sid, name, kind, family)
        gl = {g: GoalInfo(g, g, dict(t), frozenset(k for k, v in t.items() if v >= 2)) for g, t in (goals or {}).items()}
        return cls(infos, gl, dict(prereqs or {}), dict(course_skills or {}))


def _band(level: float, bands: list[float]) -> int:
    if level <= 0:
        return 0
    return 1 if level <= bands[0] else 2 if level <= bands[1] else 3


def _family_rules(cfg: dict[str, Any]) -> list[tuple[str, list[re.Pattern]]]:
    rules = cfg.get("families") or {}
    return [(f, [re.compile(p) for p in rules.get(f, [])]) for f in ("code", "quant", "verbal") if rules.get(f)]


def _family(sid: str, name: str, kind: str, rules: list[tuple[str, list[re.Pattern]]]) -> str:
    for fam, pats in rules:
        if any(p.search(sid) or p.search(name or "") for p in pats):
            return fam
    return "quant" if kind in ("HARD", "COURSE") else "verbal"  # NONCOURSE and SOFT skills are verbal


# ---------------------------------------------------------------------------------------------- the process catalogue
_CURRENT: Optional[Catalog] = None


def install(cat: Catalog) -> Catalog:
    global _CURRENT
    _CURRENT = cat
    return cat


def get() -> Catalog:
    if _CURRENT is None:
        raise RuntimeError("no skill catalogue loaded: construct AssessmentService (it loads one from Postgres) or "
                           "install one with catalog.install(...)")
    return _CURRENT


def installed() -> bool:
    return _CURRENT is not None
