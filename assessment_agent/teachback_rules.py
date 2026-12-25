"""Which skills a teach-back would help most, from the assessment engine's own signals (D55). Deterministic, no LLM.

A teach-back measures explanation (SOLO, counted at Bloom 2-5), so it is suggested where another quiz is a poor or
repeated check. The engine decides the skill and the reason; the teach-back engine chooses the lecture (it owns the
rubrics and the student's teach-back history), and the gateway joins the two (agent_gateway/teachback_tools.py).

Rules, first match per skill (config/thresholds.yaml assessment.teachback_suggest):
  T1 consolidate    low-band mastery reached, mid band not yet: explaining is the next level
  T2 concept errors the same misconception repeated on the skill
  T3 plateau        P(L) stuck in the middle after enough attempts, or wheel-spin
  T4 review due     not practised for several half-lives
  T5 goal check     a goal needs the mid band and the skill has no mid-band evidence
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any, Optional

from . import catalog as CAT
from .signals import wheel_spin

RULE_ORDER = ("T1", "T2", "T3", "T4", "T5")


def settings() -> dict[str, Any]:
    return CAT.settings().get("teachback_suggest") or {}


def _parse(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None


def needs(eng: Any, now: datetime, skills: Optional[list[str]] = None) -> list[dict[str, Any]]:
    """[{skill, rule, why, bloom_target, gap}] ranked; ``skills`` limits the check (default: every skill the
    student's engine state or goals know)."""
    cfg = settings()
    tau = float(cfg.get("t1_low_band_mastery", 0.85))
    prof = eng.profile
    pool = list(dict.fromkeys(skills or list(eng.states) + list(prof.priors)))
    out = []
    for s in pool:
        if s not in eng.states and s not in prof.priors:
            continue
        st = eng.ensure(s)
        target = prof.target_for(s)
        rule, why, bloom = None, "", 4
        low, mid = st.mastery.get("low", 0.0), st.mastery.get("mid", 0.0)
        outcomes = list(eng.outcomes.get(s, []))
        misc = Counter(eng.misconceptions.get(s, []))
        top_misc = misc.most_common(1)[0] if misc else None
        lo, hi = (cfg.get("t3_p_range") or [0.4, 0.7])
        last = _parse(eng.last_practice.get(s))
        hl = float(eng.half_life.get(s) or 7.0)
        if low >= tau and mid < tau and st.band_correct.get("low", 0) >= 2:
            rule, bloom = "T1", 4
            why = "you've got the basics; explaining it in your own words checks the next level"
        elif top_misc and top_misc[1] >= int(cfg.get("t2_misconception_repeats", 2)):
            rule, bloom = "T2", 3
            why = "the same mistake came up more than once; explaining the idea is the quickest way to fix it"
        elif (st.engaged >= int(cfg.get("t3_min_attempts", 6)) and lo <= st.p_l <= hi) or wheel_spin(outcomes):
            rule, bloom = "T3", 4
            why = "more quiz questions aren't moving your score; a teach-back looks at it differently"
        elif last is not None and (now - last).total_seconds() / 86400 >= \
                float(cfg.get("t4_review_after_half_lives", 2.0)) * hl and st.engaged > 0:
            rule, bloom = "T4", 3
            why = "it's been a while; explaining it back is a quick review"
        elif target >= 2 and st.band_correct.get("mid", 0) == 0 and st.engaged > 0:
            rule, bloom = "T5", 4
            why = "your goal needs you to apply and connect this, and nothing has checked that yet"
        if rule:
            out.append({"skill": s, "rule": rule, "why": why, "bloom_target": bloom,
                        "gap": round(max(0.0, 0.95 - st.p_l), 3), "p_l": round(st.p_l, 3),
                        "mastery": {k: round(v, 3) for k, v in st.mastery.items()}, "goal_target": target})
    out.sort(key=lambda n: (RULE_ORDER.index(n["rule"]), -n["gap"], n["skill"]))
    return out[: int(cfg.get("max_needs", 5))]
