"""Read-only analysis of what the engines produced: which track each recommendation serves, the maths screen,
time allocation, schedule validation and the roadmaps.

The roadmaps are a *derived view* built by this harness from the engine's own outputs (gaps with levels, the
committed plan, the student's weekly budget) and Supabase resources. The recommender has no multi-month roadmap
or per-goal hour budget of its own; the report says so and labels every roadmap row with its source.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Optional

from . import profile_s1 as P


def track_of(skill_ids: list[str], goal_ref: Optional[str] = None, kb: Any = None) -> str:
    if goal_ref:
        for t, spec in P.TRACKS.items():
            if goal_ref in spec["goal_ids"]:
                return t
    for t, spec in P.TRACKS.items():
        if set(skill_ids or []) & spec["skills"]:
            return t
    if goal_ref and kb is not None:  # a goal outside our three tracks: by its requirement skills
        g = kb.goals.get(goal_ref) if hasattr(kb, "goals") else None
        if g is not None:
            req = [r.skill_id for r in g.requirements]
            for t, spec in P.TRACKS.items():
                if set(req) & spec["skills"]:
                    return t
    return "other"


def _goal_ref_of(plan_goal_id: Optional[str], goals: list[dict[str, Any]]) -> Optional[str]:
    for g in goals:
        if plan_goal_id in (g.get("goal_id"), g.get("profile_ref")):
            return g.get("profile_ref")
    return plan_goal_id


def resource_meta(kb: Any, ref_id: str) -> dict[str, Any]:
    """Title, topics and skills of a weekly item's reference (resource, practice item, topic or course)."""
    c = kb
    out: dict[str, Any] = {"ref_id": ref_id, "title": None, "topics": [], "skills": [], "source": None}
    for r in c.content.resources:
        if r.id == ref_id:
            out.update(title=r.title, provider=r.provider, format=r.format, duration_min=r.duration_min,
                       difficulty=r.difficulty, topics=[cv.topic_id for cv in r.covers], source="kb.resource / derived")
            break
    else:
        for p in c.content.practice_items:
            if p.id == ref_id:
                out.update(title=p.title, format=p.type, difficulty=p.difficulty, topics=list(p.topic_ids),
                           skills=list(p.skills_evaluated), source="kb.practice_item / derived")
                break
    topics = {t.id: t for t in c.competency.topics}
    sk = set(out["skills"])
    for tid in out["topics"]:
        t = topics.get(tid)
        if t:
            sk |= {x.skill_id for x in t.teaches}
    out["skills"] = sorted(sk)
    return out


def recommendations(plan: dict[str, Any], goals: list[dict[str, Any]], kb: Any, gaps: list[dict[str, Any]],
                    course_titles: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Every weekly item and semester course, with track, maths screen, explanation and source."""
    gap_by_skill = {g["skill_id"]: g for g in gaps}
    rows: list[dict[str, Any]] = []
    wp = plan.get("weekly_plan") or {}
    for it in wp.get("items") or []:
        meta = resource_meta(kb, it["ref_id"])
        skills = sorted(set(it.get("skill_ids") or []) | set(meta["skills"]))
        rt = it.get("reason_trace") or {}
        gref = _goal_ref_of(rt.get("goal_id"), goals)
        tr = track_of(skills + ([rt.get("gap_skill")] if rt.get("gap_skill") else []), gref, kb)
        why_math = P.math_reason(title=it.get("title") or meta.get("title"), skills=skills,
                                 topics=list(it.get("topic_ids") or []) + meta["topics"])
        g = gap_by_skill.get(rt.get("gap_skill") or "")
        rows.append({"kind": "weekly_item", "resource_id": it["ref_id"], "rec_id": it["rec_id"],
                     "title": it.get("title") or meta.get("title"), "source": meta.get("source") or "engine KB",
                     "provider": meta.get("provider"), "format": it.get("format") or meta.get("format"),
                     "track": tr, "goal": gref, "stream": it.get("stream"), "skills": skills,
                     "gap_skill": rt.get("gap_skill"), "difficulty": meta.get("difficulty"),
                     "estimated_minutes": it.get("minutes"), "scheduled_time": it.get("scheduled_time"),
                     "score": it.get("score"), "priority_rank": None, "rule_ids": rt.get("rule_ids"),
                     "explanation": _explain(it, g, gref), "math_excluded_reason": why_math,
                     "prerequisites": None})
    for term in (plan.get("semester_plan") or {}).get("terms") or []:
        for c in term.get("courses") or []:
            info = course_titles.get(c["code"], {})
            rt = c.get("reason_trace") or {}
            gref = _goal_ref_of(rt.get("goal_id"), goals)
            why_math = P.math_reason(code=c["code"], title=info.get("title"), dept=info.get("dept"),
                                     skills=info.get("skills"))
            rows.append({"kind": "semester_course", "resource_id": c["code"], "title": info.get("title"),
                         "source": "kb.course (engine KB, derived from the catalogue)", "term": term["term"],
                         "slot": c.get("slot"), "credits": c.get("credits"),
                         "track": track_of(info.get("skills") or [], gref, kb), "goal": gref,
                         "stream": c.get("stream"), "skills": info.get("skills"), "prerequisites": info.get("prereq"),
                         "explanation": c.get("why"), "rule_ids": rt.get("rule_ids"),
                         "math_excluded_reason": why_math})
        for oc in term.get("open_courses") or []:
            meta = resource_meta(kb, oc["resource_id"])
            why_math = P.math_reason(title=meta.get("title"), skills=meta["skills"], topics=meta["topics"])
            rows.append({"kind": "open_course", "resource_id": oc["resource_id"], "title": meta.get("title"),
                         "term": term["term"], "track": track_of(meta["skills"], None, kb), "stream": oc.get("stream"),
                         "explanation": oc.get("why"), "math_excluded_reason": why_math, "source": meta.get("source")})
    weekly = [r for r in rows if r["kind"] == "weekly_item"]
    for i, r in enumerate(sorted(weekly, key=lambda r: -(r.get("score") or 0)), 1):
        r["priority_rank"] = i
    by_track: dict[str, list] = defaultdict(list)
    for r in rows:
        by_track[r["track"]].append(r)
    dup = defaultdict(int)
    for r in weekly:
        dup[r["resource_id"]] += 1
    return {"rows": rows, "by_track": dict(by_track),
            "math_violations": [r for r in rows if r["math_excluded_reason"]],
            "duplicates": {k: v for k, v in dup.items() if v > 1}}


def _explain(it: dict[str, Any], gap: Optional[dict[str, Any]], gref: Optional[str]) -> str:
    rt = it.get("reason_trace") or {}
    bits = [f"stream {it.get('stream')}"]
    if gref:
        bits.append(f"goal {gref}")
    if rt.get("gap_skill"):
        bits.append(f"closes gap in {rt['gap_skill']}"
                    + (f" (level {gap['current']:.2f} -> {gap['target']:.2f})" if gap else ""))
    if rt.get("rule_ids"):
        bits.append("rules " + ",".join(rt["rule_ids"]))
    return "; ".join(bits)


# ---------------------------------------------------------------- schedule validation
def schedule_checks(blocks: list[dict[str, Any]], academic: list[dict[str, Any]], weekly_items: list[dict[str, Any]],
                    kb: Any, goals: list[dict[str, Any]]) -> dict[str, Any]:
    def _dt(x: str) -> datetime:
        return datetime.fromisoformat(x)

    evs = sorted(blocks, key=lambda e: e["start"])
    overlaps = []
    for a, b in zip(evs, evs[1:]):
        if _dt(b["start"]) < _dt(a["end"]):
            overlaps.append([a.get("event_id"), b.get("event_id")])
    clashes = []
    for e in evs:
        for c in academic:
            if c.get("all_day") or c.get("busy") in ("FREE", False):
                continue
            if _dt(e["start"]) < _dt(c["end"]) and _dt(c["start"]) < _dt(e["end"]):
                clashes.append([e.get("event_id"), c.get("event_id"), c.get("title")])
    per_week: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    by_ref = {i.get("event_id"): i for i in weekly_items if i.get("event_id")}
    for e in evs:
        d = _dt(e["start"]).date()
        wk = (d - timedelta(days=d.weekday())).isoformat()
        mins = (_dt(e["end"]) - _dt(e["start"])).total_seconds() / 60
        it = by_ref.get(e.get("event_id")) or {}
        skills = list(it.get("skill_ids") or []) or list((e.get("links") or {}).get("skill_ids") or [])
        tr = track_of(skills, _goal_ref_of((it.get("reason_trace") or {}).get("goal_id"), goals), kb) if it else "unlinked"
        per_week[wk][tr] += mins
        per_week[wk]["total"] += mins
    limits = {"sde": 6 * 60, "creative": 13 * 60, "total": 19 * 60}
    viol = []
    for wk, m in per_week.items():
        creative = m.get("game", 0) + m.get("video", 0)
        if m.get("total", 0) > limits["total"] + 1:
            viol.append({"week": wk, "rule": "total <= 19 h", "minutes": m["total"]})
        if m.get("sde", 0) > limits["sde"] + 1:
            viol.append({"week": wk, "rule": "SDE <= 6 h", "minutes": m["sde"]})
        if creative > limits["creative"] + 1:
            viol.append({"week": wk, "rule": "creative <= 13 h", "minutes": creative})
    return {"n_blocks": len(evs), "overlaps": overlaps, "academic_clashes": clashes,
            "minutes_per_week": {k: dict(v) for k, v in per_week.items()}, "limit_violations": viol}


# ---------------------------------------------------------------- allocation and roadmaps (derived view)
def allocation(start: date, weeks: int = 36, editing_weeks: int = 8, sde: float = 6.0, creative: float = 13.0,
               editing_gap_h: float = 0.0, game_gap_h: float = 0.0, game_weeks: int = 35) -> list[dict[str, Any]]:
    """Weekly hours per track. SDE is fixed at its supplied 6 h. The 13 creative hours are split by the hours each
    creative track still needs divided by the weeks left to its deadline (editing: 8 weeks, game design: ~8 months),
    with a floor of 2 h each so neither stalls; after the editing deadline editing keeps 1 h of maintenance."""
    out = []
    ed_left, gm_left = editing_gap_h, game_gap_h
    for w in range(weeks):
        wk = start + timedelta(weeks=w)
        if w < editing_weeks:
            need_e = ed_left / max(1, editing_weeks - w)
            need_g = gm_left / max(1, game_weeks - w)
            tot = need_e + need_g
            e = creative * need_e / tot if tot > 0 else creative / 2
            e = min(max(e, 2.0), creative - 2.0)
            g = creative - e
        else:
            e, g = 1.0, creative - 1.0
        ed_left = max(0.0, ed_left - e)
        gm_left = max(0.0, gm_left - g)
        out.append({"week": w + 1, "week_start": wk.isoformat(), "sde_h": sde, "editing_h": round(e, 2),
                    "game_h": round(g, 2), "total_h": round(sde + e + g, 2)})
    return out


def roadmap(track: str, gaps: list[dict[str, Any]], resources: list[dict[str, Any]], hours_per_week: list[float],
            start: date, unit: str, hours_per_level: float, kb: Any) -> dict[str, Any]:
    """Order the track's gap skills (essential first, then largest gap), place each in the weeks its hours fill.
    Hours per skill = level gap x hours_per_level (the onboarding config's estimate, not a measured rate)."""
    spec = P.TRACKS[track]
    names = {s.id: s.name for s in kb.competency.skills}
    mine = [g for g in gaps if g["skill_id"] in spec["skills"] or g.get("goal_id") in spec["goal_ids"]]
    mine = [g for g in mine if not P.math_reason(skills=[g["skill_id"]])]
    excluded = [g for g in gaps if (g["skill_id"] in spec["skills"] or g.get("goal_id") in spec["goal_ids"])
                and P.math_reason(skills=[g["skill_id"]])]
    mine.sort(key=lambda g: (not g.get("essential"), -g["gap"]))
    res_by_skill: dict[str, list] = defaultdict(list)
    for r in resources:
        for s in r.get("skills") or []:
            res_by_skill[s].append(r)
    milestones, t, cursor = [], 0, 0.0
    total_needed = sum(g["gap"] * hours_per_level for g in mine)
    cum = 0.0
    for g in mine:
        need = g["gap"] * hours_per_level
        cum += need
        # find the period index where cumulative hours reach cum
        acc, idx = 0.0, None
        for i, h in enumerate(hours_per_week):
            acc += h
            if acc >= cum:
                idx = i
                break
        res = res_by_skill.get(g["skill_id"], [])
        milestones.append({
            "skill_id": g["skill_id"], "skill": names.get(g["skill_id"], g["skill_id"]), "goal": g.get("goal_id"),
            "essential": g.get("essential"), "level_now": round(g["current"], 2), "level_target": g["target"],
            "estimated_hours": round(need, 1), "cumulative_hours": round(cum, 1),
            "due_" + unit: (idx + 1) if idx is not None else None,
            "due_date": (start + timedelta(weeks=idx + 1)).isoformat() if idx is not None else None,
            "fits_in_horizon": idx is not None,
            "supabase_resources": [{"id": r["id"], "title": r.get("title"), "source": r.get("source")} for r in res[:4]],
            "resource_status": "available" if res else "NO SUPABASE RESOURCE for this skill",
            "source": "engine gap (recommendation.get_gaps) + Supabase resources; schedule derived by harness"})
    capacity = sum(hours_per_week)
    return {"track": track, "label": spec["label"], "unit": unit, "start": start.isoformat(),
            "horizon_" + unit + "s": len(hours_per_week), "hours_available": round(capacity, 1),
            "hours_needed_estimate": round(total_needed, 1),
            "feasible_in_horizon": total_needed <= capacity + 1e-6,
            "hours_per_level_assumption": hours_per_level, "milestones": milestones,
            "excluded_math_skills": [g["skill_id"] for g in excluded],
            "label_note": "derived by the simulation harness from engine gaps; the recommender has no roadmap "
                          "feature and no measured mastery for S1 (assessment engine disabled)"}
