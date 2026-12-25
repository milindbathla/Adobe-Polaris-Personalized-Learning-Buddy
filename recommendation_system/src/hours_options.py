"""When the week's hours cannot hold the plan: the same scheduler at a few larger budgets, run side by side (D136).

The stored plan is planned at preferences.hours_per_week. If it has a deadline clash or a block with no room, the
scheduler is run again at base + ln(1 + base) x log2(1 + k) hours, so each extra step is smaller than the last, and the extra grows with
the log of the base only (a flat 120 % of 50 h would be absurd), and the smallest budget that clears every clash is reported for the agent to suggest. Read only."""
from __future__ import annotations

import copy
import math
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from .models import WeeklyPlan, settings


def clashes(plan: WeeklyPlan) -> list[str]:
    return [n for w in plan.per_week for n in w.notes if n.startswith("DEADLINE_CLASH")] + list(plan.unscheduled)


def budgets(base: float) -> list[float]:
    cfg = settings("hours_options")
    scale = float(cfg.get("scale", 1.0)) * math.log1p(base)  # grows with the log of the base only, so the share shrinks
    n = max(0, min(int(cfg.get("runs", 3)), (os.cpu_count() or 2) - 1))
    return [h for h in (round(base + scale * math.log2(1 + k)) for k in range(1, n + 1)) if h <= float(cfg.get("max_hours", 60))]


def hours_options(engine: Any, st: Any, now: datetime, gap_set: Any) -> dict[str, Any]:
    base = float(st.preferences.hours_per_week)
    here = clashes(engine.stage_weekly(st, now, gap_set))
    out: dict[str, Any] = {"hours_per_week": base, "fits": not here, "clashes": here, "options": [],
                           "smallest_fit_hours": None}
    if not here:
        return out

    def run(h: float) -> dict[str, Any]:
        s = copy.deepcopy(st)  # each run plans on its own copy: the scheduler and the skill object mutate state
        s.preferences.hours_per_week = h
        c = clashes(engine.stage_weekly(s, now, gap_set))
        return {"hours_per_week": h, "fits": not c, "clashes": c}

    hs = budgets(base)
    if hs:
        with ThreadPoolExecutor(max_workers=len(hs)) as pool:
            out["options"] = list(pool.map(run, hs))
    out["smallest_fit_hours"] = next((o["hours_per_week"] for o in out["options"] if o["fits"]), None)
    return out
