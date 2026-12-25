"""Minor eligibility and progress (UG manual 10.4), computed from the ingested minor template (kb.minor /
kb.minor_group / kb.minor_course) and the student's record and plan. Deterministic; the planner and the buddy read
the same answer (C1, simulation 2026-11-27)."""
from __future__ import annotations

from typing import Any, Optional

from .models import Minor, Profile


def current_semester(profile: Profile) -> int:
    kind = str(profile.current_term).split("-")[-1]
    return 2 * (int(profile.current_year) - 1) + (2 if kind == "EVEN" else 1)


def _base(code: str) -> str:
    # the template prints suffixed codes (CS330A); the engine KB may hold either spelling
    return code[:-1] if code and code[-1].isalpha() and code[-2:-1].isdigit() else code


def minor_status(minor: Minor, profile: Profile, credits: dict[str, int],
                 planned: Optional[set[str]] = None) -> dict[str, Any]:
    """Where the student stands on one minor: the application window (open, ahead, passed), credits done and
    planned against the minimum, and for each group what is still missing. ``credits`` maps course code to
    credits (the engine KB's courses)."""
    planned = {_base(c) for c in (planned or set())}
    done = {_base(c.code) for c in profile.completed_courses}
    have = done | planned
    sem = current_semester(profile)
    cr = {_base(k): v for k, v in credits.items()}
    done_cr = sum(cr.get(_base(c), 0) for c in minor.courses if _base(c) in done)
    plan_cr = sum(cr.get(_base(c), 0) for c in minor.courses if _base(c) in planned and _base(c) not in done)
    missing: list[str] = []
    for g in minor.groups:
        hit = [s for s in g.slots if any(_base(c) in have for c in s)]
        if g.kind == "compulsory":
            missing += [" or ".join(s) for s in g.slots if s not in hit]
        elif g.n_required and len(hit) < g.n_required:
            missing.append(f"{g.n_required - len(hit)} more of " + ", ".join("/".join(s) for s in g.slots
                                                                               if s not in hit))
    window = ("open" if sem in minor.apply_semesters else
              "ahead" if sem < min(minor.apply_semesters, default=sem) else "passed")
    return {"minor_id": minor.id, "name": minor.name, "semester": sem, "apply_window": window,
            "apply_semesters": list(minor.apply_semesters), "credits_done": done_cr, "credits_planned": plan_cr,
            "min_credits": minor.min_credits, "max_credits": minor.max_credits,
            "on_track": done_cr + plan_cr >= minor.min_credits and not missing, "missing": missing}
