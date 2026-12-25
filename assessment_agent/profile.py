"""Student profile for the assessment engine, built from the shared student record (decision D33).

The student is the one the recommender plans for (student.student, their goals, mastery and course records). The
survey is no longer parsed here: onboarding already turned it into recommender mastery (one SELF_REPORT reading
per mapped skill), so the assessment engine reads that, and a later assessment result flows back into it.

Skills in scope: what the student's goals require, what their current courses teach, and what the recommender
already has an estimate for. A skill outside that set (a caller asking for it) gets a prior on demand.

Per-skill prior (the assessment-design doc's pooled Beta of virtual answers), layers in order:
  subject_default   the cohort default
  mastery           the recommender's p_mastery, weighted more when it rests on practice (has_practice)
  course_grade      each completed course that teaches the skill: its grade, decayed by terms since
  prerequisites     only when nothing direct is known: the prerequisite skills' posteriors, scaled down
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional

from . import catalog as CAT
from . import config as C

SUBJECT_DEFAULT = 0.35          # mu_s until the cohort is large enough to average (doc placeholder)
DEPT_CLUSTER = {
    "AE": "CORE_ENGG", "BSBE": "SCIENCE", "CHE": "CORE_ENGG", "CHM": "SCIENCE", "CE": "CORE_ENGG",
    "CSE": "CS_ADJACENT", "CYB": "CS_ADJACENT", "ES": "SCIENCE", "ECO": "HUMANITIES_ECON", "EE": "CS_ADJACENT",
    "MSE": "CORE_ENGG", "MTH": "CS_ADJACENT", "ME": "CORE_ENGG", "PHY": "SCIENCE", "SDS": "CS_ADJACENT",
    "DES": "DESIGN_MGMT", "IME": "DESIGN_MGMT", "HSS": "HUMANITIES_ECON", "SUS": "DESIGN_MGMT",
    "CGS": "HUMANITIES_ECON",
}


@dataclass
class SkillPrior:
    skill: str
    p_l0: float
    n0: float
    sources: list[dict[str, Any]] = field(default_factory=list)  # [{layer, x, n}]

    @property
    def theta0(self) -> float:
        p = min(max(self.p_l0, 1e-4), 1 - 1e-4)
        return math.log(p / (1 - p))


class _Priors(dict):
    """skill -> SkillPrior, computed on first use for a skill outside the student's scope."""

    def __init__(self, profile: "StudentProfile"):
        super().__init__()
        self._p = profile

    def __missing__(self, skill: str) -> SkillPrior:
        pr = self._p.prior(skill)
        self[skill] = pr
        return pr


@dataclass
class StudentProfile:
    respondent_id: str
    programme: Optional[str] = None
    department: Optional[str] = None
    year_of_study: Optional[int] = None
    current_term: Optional[str] = None
    cpi: Optional[float] = None
    goals: list[str] = field(default_factory=list)
    mastery: dict[str, dict[str, Any]] = field(default_factory=dict)
    completed: list[dict[str, Any]] = field(default_factory=list)
    current_courses: list[str] = field(default_factory=list)
    priors: dict[str, SkillPrior] = field(default_factory=dict)
    quiz_scope: dict[str, int] = field(default_factory=dict)   # skill -> rank: the recommender's quiz scope (D130)

    # ---- scope and targets ----------------------------------------------------------------------------------------
    @property
    def scope(self) -> list[str]:
        """The skills this student is assessed on by default, in a stable order: the recommender's quiz scope (D130:
        the skill set's skills with work left, no non-course skills, prerequisites first, then by deadline), then current courses' skills, then skills the recommender already estimates."""
        cat = CAT.get()
        out: dict[str, None] = {}
        if self.quiz_scope:
            # the skill set already holds goal skills and current courses' and backlogs' skills, in quiz order
            for s in self.quiz_scope:
                if cat.has(s):
                    out[s] = None
        else:  # no recommender wired (assessment run alone): the goals' own requirements
            reqs = sorted({(s, max(cat.target(g, s) for g in self.goals)) for g in self.goals
                           for s in (cat.goals[g].targets if g in cat.goals else {})}, key=lambda r: (-r[1], r[0]))
            for s, _ in reqs:
                out[s] = None
        for c in self.current_courses:
            for s in cat.skills_for_course(c)[:2]:
                out[s] = None
        for s in sorted(self.mastery):
            if cat.has(s):
                out[s] = None
        return list(out)

    def target_for(self, skill: str) -> int:
        """Highest target over the student's goals (1..3); a skill no goal needs, or no goal at all, gets 1
        (a basic check)."""
        cat = CAT.get()
        t = max((cat.target(g, skill) for g in self.goals), default=0)
        return t or 1

    @property
    def skill_level(self) -> dict[str, Optional[float]]:
        """The recommender's level estimate (0-4) per skill it knows; the blueprint ranks shortfalls with it."""
        return {k: round(4 * v["p_mastery"], 3) if v.get("p_mastery") is not None else None for k, v in self.mastery.items()}

    def conflict_pairs(self) -> list[tuple[str, str]]:
        """A goal needs the skill at the mid band or above but the recommender's mastery for it, after practice,
        is still low: the student has tried and is struggling (the survey's level 1 / evidence 2 case)."""
        cat = CAT.get()
        out = []
        for g in self.goals:
            for s, t in (cat.goals[g].targets.items() if g in cat.goals else ()):
                m = self.mastery.get(s) or {}
                if t >= 2 and m.get("has_practice") and float(m.get("p_mastery") or 0) < 0.3:
                    out.append((g, s))
        return out

    def gap(self, goal: str) -> Optional[float]:
        """Share of the goal's target still missing: sum(max(0, target - level)) / sum(target), level on the
        assessment's 0-3 scale from the recommender's 0-4 estimate."""
        cat = CAT.get()
        g = cat.goals.get(goal)
        if g is None or not g.targets:
            return None
        num = den = 0.0
        for s, t in g.targets.items():
            p = (self.mastery.get(s) or {}).get("p_mastery")
            lv = 0.0 if p is None else 3.0 * float(p)
            num += max(0.0, t - lv)
            den += t
        return round(num / den, 3) if den else None

    @property
    def dept_cluster(self) -> str:
        return DEPT_CLUSTER.get(self.department or "", "OTHER")

    def summary(self) -> dict[str, Any]:
        cat = CAT.get()
        return {
            "student_id": self.respondent_id, "programme": self.programme, "year_of_study": self.year_of_study,
            "department": self.department, "dept_cluster": self.dept_cluster, "cpi": self.cpi,
            "goals": [{"goal_id": g, "name": cat.goals[g].name if g in cat.goals else g} for g in self.goals],
            "skills_in_scope": len(self.scope), "current_courses": self.current_courses,
            "conflicts": [f"{g}:{s}" for g, s in self.conflict_pairs()],
        }

    # ---- priors --------------------------------------------------------------------------------------------------
    def prior(self, skill: str, prereq_posteriors: Optional[dict[str, float]] = None) -> SkillPrior:
        cat = CAT.get()
        pc = (CAT.settings().get("priors") or {})
        mu = SUBJECT_DEFAULT
        sources: list[dict[str, Any]] = [{"layer": "subject_default", "x": mu, "n": C.PRIOR_WEIGHT_SUBJECT}]
        direct = False
        m = self.mastery.get(skill)
        if m and (m.get("has_theory") or m.get("has_practice") or m.get("p_mastery")):
            if m.get("basis") == "self_report":
                # onboarding's prior from a self-confidence rating or a resume mention (D41): a belief, weighed as one
                layer, n = "self_report_mastery", float(pc.get("mastery_weight_self_report", 1.0))
            else:
                layer = "recommender_mastery"
                n = float(pc.get("mastery_weight_tested" if m.get("has_practice") else "mastery_weight", 3.0))
            sources.append({"layer": layer, "x": min(0.99, max(0.01, float(m.get("p_mastery") or 0))), "n": n})
            direct = True
        terms_now = _term_index(self.current_term)
        for g in self.completed:
            skills = cat.skills_for_course(g.get("code", ""))
            if skill not in skills:
                continue
            x = C.GRADE_VALUE.get(str(g.get("grade", "")).upper()[:1])
            if x is None:
                continue
            t_idx = _term_index(g.get("term"))
            ago = max(0.0, (terms_now - t_idx) / 2) if terms_now is not None and t_idx is not None else 1.0
            share = 1.0 / len(skills) if pc.get("grade_course_share", True) else 1.0
            n = C.PRIOR_WEIGHT_GRADE * C.GRADE_DECAY_PER_YEAR ** ago * share
            sources.append({"layer": f"course_grade:{g.get('code')}", "x": x, "n": round(n, 3)})
            direct = True
        pre = cat.prereqs.get(skill, [])
        if not direct and pre:
            post = prereq_posteriors if prereq_posteriors is not None else {
                s: self.prior(s, {}).p_l0 for s in pre}
            vals = [post[s] for s in pre if s in post]
            if vals:
                sources.append({"layer": "prerequisites", "x": C.PRIOR_PREREQ_FACTOR * sum(vals) / len(vals),
                                "n": C.PRIOR_WEIGHT_PREREQ})
        alpha = sum(s["n"] * s["x"] for s in sources)
        beta = sum(s["n"] * (1 - s["x"]) for s in sources)
        return SkillPrior(skill, alpha / (alpha + beta), alpha + beta, sources)


def _term_index(term: Optional[str]) -> Optional[int]:
    """'2027-EVEN' -> 2 * 2027 + 1; None when unreadable."""
    if not term or "-" not in str(term):
        return None
    y, k = str(term).split("-", 1)
    try:
        return 2 * int(y) + (1 if k.upper().startswith("EVEN") else 0)
    except ValueError:
        return None


def from_record(rec: Any) -> StudentProfile:
    """A StudentProfile from db.StudentRecord, with priors for every skill in scope."""
    p = StudentProfile(rec.student_id, rec.programme, rec.department, rec.year_of_study, rec.current_term, rec.cpi,
                       list(rec.goals), dict(rec.mastery), list(rec.completed), list(rec.current_courses),
                       quiz_scope=dict(getattr(rec, "quiz_scope", None) or {}))
    attach_priors(p)
    return p


def attach_priors(p: StudentProfile) -> None:
    """Two passes, as the doc's prerequisite layer needs the other skills' first-pass posteriors."""
    scope = p.scope
    first = {s: p.prior(s, {}).p_l0 for s in scope}
    pri = _Priors(p)
    for s in scope:
        pri[s] = p.prior(s, first)
    p.priors = pri
