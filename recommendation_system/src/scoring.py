"""Course and material value (D112).

    S(c) = w_stream * r / (1 + r),   r = gap closed per hour = sum_k gain_k * gap_k / hours

The semester solver ranks courses by it; the weekly plan no longer reads it (time comes from hours per skill,
src/weekly_scheduler.py). Items the student completed or rejected are filtered out, not penalised. Every value
comes from the candidate alone, so scores are reproducible; ties are broken by ``cand_id``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from . import materials
from .candidates import Candidate, CandidateContext
from .models import Rules


@dataclass
class ScoredCandidate:
    candidate: Candidate
    score: float
    features: dict[str, float]

    @property
    def cand_id(self) -> str:
        return self.candidate.cand_id


def _sort_key(s: ScoredCandidate):
    return (-s.score, s.cand_id)


class Scorer:
    def __init__(self, rules: Rules):
        self.rules = rules

    def score_one(self, c: Candidate, ctx: CandidateContext) -> ScoredCandidate:
        hours = max(c.minutes / 60.0, 0.25)
        r = sum(v * (ctx.gap_set[k].gap if k in ctx.gap_set else 0.0) for k, v in c.gains.items()) / hours
        gain_hr = r / (1.0 + r)
        # the student's format preference (and a material they picked) ranks media and practice
        liked = materials.weight(ctx.preferences, c.ref_id, c.format) if c.kind in ("media", "practice") else 1.0
        return ScoredCandidate(c, round(ctx.goals.weight(c.stream) * gain_hr * liked, 6), {"gain_hr": round(gain_hr, 6)})

    def rank(self, cands: list[Candidate], ctx: CandidateContext,
             budget_minutes: Optional[float] = None) -> list[ScoredCandidate]:
        done = set(ctx.preferences.completed_items) | set(ctx.preferences.rejected_items)
        return sorted((self.score_one(c, ctx) for c in cands if c.ref_id not in done), key=_sort_key)
