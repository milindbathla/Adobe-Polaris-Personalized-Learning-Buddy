"""Blueprint (doc step 1, deterministic). The engine decides what to test.

A blueprint is a list of cells: skill x Bloom level x difficulty band x format x
count. Cells come from the student's gaps (goal target minus current level,
weighted by the pooled prior), the assessment type's Bloom range and length,
and optional bank shortfalls. The LLM never picks the topic or the level.
Skills are the recommender's (catalog.py, D33); a skill's family decides its formats.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from . import catalog as CAT
from . import config as C
from .profile import StudentProfile
from .taxonomy import ASSESSMENT_TYPES, TARGET_TO_BAND

BAND_BLOOM = {"low": (1, 2), "mid": (3, 4), "high": (5, 6)}


@dataclass
class Cell:
    student_id: str
    assessment_type: str
    skill: str
    bloom_level: int
    difficulty_band: str
    format: str
    count: int
    target_level: int
    prior_p_l0: float
    reason: str
    course_code: str = ""          # optional: pin the item to one course's syllabus
    cell_id: str = ""
    topic: str = ""                # optional: syllabus topic assigned by the engine (per slot)
    max_item_time_s: int = 0       # time budget per item; 0 = take it from the assessment type

    def budget(self) -> int:
        return self.max_item_time_s or ASSESSMENT_TYPES[self.assessment_type].max_item_time_s

    def __post_init__(self) -> None:
        if not self.cell_id:
            self.cell_id = (f"{self.assessment_type}:{self.skill}:b{self.bloom_level}:{self.difficulty_band}:"
                            f"{self.format}" + (f":{self.course_code}" if self.course_code else ""))

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["max_item_time_s"] = self.budget()
        return d


def difficulty_band(p_l0: float) -> str:
    """Aim items where predicted accuracy is informative (near 0.5-0.7)."""
    if p_l0 < 0.35:
        return "easy"
    if p_l0 < 0.65:
        return "medium"
    return "hard"


def choose_format(skill: str, bloom: int, slot: int) -> str:
    """Deterministic format rule. `slot` alternates formats inside a cell group."""
    if bloom >= 5:
        return "rubric_task"
    if bloom >= 3:
        family = CAT.get().family(skill)  # code | quant | verbal (catalogue, config assessment.catalogue.families)
        if family == "code":
            # a program cannot be graded when this server does not run student code
            return "code" if C.ENABLE_CODE_EXEC and slot % 2 == 0 else "staged"
        if family == "quant":
            return "staged" if slot % 2 == 0 else "numeric"
        return "short_text" if slot % 2 == 0 else "mcq_4"
    # Bloom 1-2 is always an MCQ: a numeric item is a calculation, which SKILL.md defines as Apply (3). The old
    # rule (numeric for every third quant slot) asked for Understand-labelled calculations.
    return "mcq_4"


def skill_priorities(p: StudentProfile) -> list[tuple[str, float, int]]:
    """(skill, priority, target) over the student's skills in scope, in the order a quiz takes them: by the quiz
    scope's rank, then by priority = target-weighted shortfall of the prior (the shortfall uses the
    recommender's level estimate (0-4) on the 0-3 target scale)."""
    out = []
    levels = p.skill_level
    for s in p.scope:
        t = p.target_for(s)
        if t <= 0:
            continue
        prior = p.priors[s].p_l0 if p.priors else 0.3
        lv = levels.get(s)
        shortfall = max(0.0, t - (3.0 * float(lv) / 4.0 if lv is not None else 0.0))
        conflict_boost = 1.0 if any(cs == s for _, cs in p.conflict_pairs()) else 0.0
        out.append((s, t * (1 - prior) + 0.5 * shortfall + conflict_boost, t))
    # the quiz scope's rank comes first (D130: prerequisites, then by deadline); the gap breaks ties. Skills
    # outside it (the fallback scope's course and estimated skills) come after it.
    last = 1 + max(p.quiz_scope.values(), default=0)
    out.sort(key=lambda r: (p.quiz_scope.get(r[0], last), -r[1]))
    return out


def _bloom_ladder(lo: int, hi: int, n: int, p_l0: float) -> list[int]:
    """Spread n Bloom levels over [lo, hi], skewed up for stronger priors."""
    if n <= 0:
        return []
    if lo == hi:
        return [lo] * n
    start = lo if p_l0 < 0.5 else min(hi, lo + 1)
    return [min(hi, start + (i * (hi - start + 1)) // n) for i in range(n)]


def build_blueprint(p: StudentProfile, assessment_type: str, *, skills: list[str] | None = None,
                    n_items: int | None = None, bank_counts: dict[tuple[str, int], int] | None = None
                    ) -> list[Cell]:
    at = ASSESSMENT_TYPES[assessment_type]
    pri = skill_priorities(p)
    if skills:
        pri = [r for r in pri if r[0] in skills] or [(s, 1.0, p.target_for(s) or 1) for s in skills]
    if not pri:
        return []
    cells: list[Cell] = []

    def add(skill: str, target: int, bloom: int, slot: int, reason: str) -> None:
        prior = p.priors[skill].p_l0
        fmt = choose_format(skill, bloom, slot)
        cells.append(Cell(p.respondent_id, assessment_type, skill, bloom, difficulty_band(prior), fmt, 1, target,
                          round(prior, 3), reason))

    if assessment_type in ("warmup", "check_level", "review"):
        per_skill = n_items or at.items_max
        chosen = pri if skills else pri[:3]
        for s, _, t in chosen:
            for i, b in enumerate(_bloom_ladder(at.bloom_min, at.bloom_max, per_skill, p.priors[s].p_l0)):
                add(s, t, b, i, f"{at.name}: prior {p.priors[s].p_l0:.2f}, target {t}")
    elif assessment_type in ("practice", "quiz"):
        per_skill = n_items or at.items_min
        for s, _, t in (pri if skills else pri[:2]):
            # Ramp from the practice floor up to the band the goal target needs (capped at practice max).
            band = TARGET_TO_BAND.get(t, "low")
            lo = at.bloom_min
            hi = min(at.bloom_max, BAND_BLOOM[band][1])
            for i, b in enumerate(_bloom_ladder(lo, max(lo, hi), per_skill, p.priors[s].p_l0)):
                add(s, t, b, i, f"practice toward {band} band (target {t})")
    elif assessment_type == "checkpoint":
        total = n_items or at.items_min
        weights = [w for _, w, _ in pri]
        wsum = sum(weights) or 1.0
        alloc = [max(1, round(total * w / wsum)) for w in weights]
        while sum(alloc) > total:
            alloc[alloc.index(max(alloc))] -= 1
        for (s, _, t), k in zip(pri, alloc):
            for i, b in enumerate(_bloom_ladder(at.bloom_min, at.bloom_max, k, p.priors[s].p_l0)):
                add(s, t, b, i, f"checkpoint share {k}/{total}")
    elif assessment_type == "goal_mastery":
        n = n_items or at.items_max
        top = [r for r in pri if r[2] >= 2][:n] or pri[:n]
        for i, (s, _, t) in enumerate(top):
            b = {1: 4, 2: 4, 3: 5}.get(t, 4) if i else 6 if t >= 3 else 5
            add(s, t, b, i, f"goal-level mastery for target {t}")
            cells[-1].format = "rubric_task"
    else:
        raise ValueError(f"unknown assessment type {assessment_type}")

    if bank_counts:
        cells = [c for c in cells if bank_counts.get((c.skill, c.bloom_level), 0) < 8]  # doc open decision: 8/cell
    return _merge(cells)


def _merge(cells: list[Cell]) -> list[Cell]:
    merged: dict[tuple, Cell] = {}
    for c in cells:
        key = (c.skill, c.bloom_level, c.difficulty_band, c.format, c.course_code)
        if key in merged:
            merged[key].count += 1
        else:
            merged[key] = c
    return list(merged.values())
