"""Goal resolution, suggestions and their advantages / disadvantages (onboarding/DESIGN.md section 5).

Every ranking is ``kb.concept_match`` / ``kb.concept_neighbor`` in Postgres; every pro and con is a computed fact
with its basis. Nothing is a probability of success.
"""
from __future__ import annotations

from typing import Any, Optional

import psycopg

from . import assess as A
from . import similarity as SIM

GOAL_KINDS = ["goal", "track"]

# Category -> goal tags that belong to it, and words that anchor the category when the student typed nothing.
CATEGORIES: dict[str, dict[str, Any]] = {
    "job": {"tags": {"placement", "t1", "software", "coding", "data_science", "ml", "ai", "topic_corr"},
            "seed": "job role placement career"},
    "higher_studies": {"tags": {"global", "gate", "exam", "research"},
                       "seed": "higher education masters phd research graduate school"},
    "business": {"tags": {"global", "t1"}, "seed": "entrepreneurship startup venture business founder"},
    "competitive_exam": {"tags": {"competitive", "gate", "exam"},
                         "seed": "competitive examination civil services public service entrance exam"},
    "creative_sports": {"tags": {"creative", "competitive"}, "seed": "creative arts sports performance passion"},
}


def _goal_rows(c: psycopg.Connection) -> dict[str, dict[str, Any]]:
    """Engine goals in the concept index (the only goals a plan can be built for)."""
    return {r["concept_ref"]: r for r in c.execute(
        "SELECT concept_ref, kind, engine_id, label, detail FROM kb.concept WHERE kind = ANY(%s) "
        "AND (detail ->> 'engine_goal')::boolean IS TRUE", (GOAL_KINDS,))}


def _topic_lift() -> float:
    try:
        from . import config as C
        return float((C.thresholds().get("resolve") or {}).get("topic_lift", 0.85))
    except Exception:  # noqa: BLE001
        return 0.85


def rank_goals(c: psycopg.Connection, text: str, *, top_n: int = 10, tags: Optional[set[str]] = None,
               via_topics: bool = False) -> list[dict[str, Any]]:
    """Free text -> engine goals. Direct goal / track hits, plus careers lifted to goals over the neighbour graph.

    ``via_topics``: a goal's own workbook topics also count, lifted to the goal that owns them (score x topic_lift).
    A long goal label ("Immersive Tech (AR/VR), 3D & Game Design", "Creator Economy & Independent Digital Media")
    covers few of a student's words, so "game design" ranked game *careers* first and "video editing" / "YouTube
    content creation" never reached Creator Economy, whose topics ("Video, livestream and podcast production",
    "Editing, accessibility and publishing workflow") match them directly (S1 simulation)."""
    goals = _goal_rows(c)
    best: dict[str, dict[str, Any]] = {}

    def put(ref: str, score: float, why: list[dict[str, Any]]) -> None:
        g = goals.get(ref)
        if g is None:
            return
        if tags and not (set((g["detail"] or {}).get("tags", [])) & tags):
            return
        cur = best.get(ref)
        if cur is None or score > cur["score"]:
            best[ref] = {"concept_ref": ref, "goal_id": g["engine_id"], "name": g["label"], "kind": g["kind"],
                         "score": round(float(score), 4), "why": why}

    hits = SIM.match(c, text, GOAL_KINDS + ["career"] + (["topic"] if via_topics else []), top_n=60)
    careers, topics = [], []
    for h in hits:
        if h["kind"] in GOAL_KINDS:
            put(h["concept_ref"], h["score"], h["via"] or [])
        elif h["kind"] == "topic":
            topics.append(h)
        else:
            careers.append(h)
    if topics:
        lift = _topic_lift()
        owners = {r["concept_ref"]: r["detail"] or {} for r in c.execute(
            "SELECT concept_ref, detail FROM kb.concept WHERE concept_ref = ANY(%s)", ([h["concept_ref"] for h in topics],))}
        for h in topics:
            for m in (owners.get(h["concept_ref"]) or {}).get("members") or []:
                if m.get("owner_kind") == "goal" and m.get("owner"):
                    put(f"goal:{m['owner']}", float(h["score"]) * lift,
                        [{"topic": h["concept_ref"], "label": h["label"], "score": round(float(h["score"]), 4)}])
    if careers:
        lifted = SIM.neighbors(c, [h["concept_ref"] for h in careers], GOAL_KINDS, limit=60)
        cscore = {h["concept_ref"]: float(h["score"]) for h in careers}
        for g in lifted:
            src = max(g["via"], key=lambda v: cscore.get(v["anchor"], 0) * v["sim"])
            s = cscore.get(src["anchor"], 0) * float(src["sim"])
            put(g["concept_ref"], s, [{"career": src["anchor"], "sim": src["sim"]}])
    return sorted(best.values(), key=lambda g: (-g["score"], g["concept_ref"]))[:top_n]


def resolve(c: psycopg.Connection, text: str, cfg: dict[str, Any]) -> dict[str, Any]:
    """confident | ambiguous | none, with candidates (skill file section 6). Confident still needs a confirm."""
    r = cfg["resolve"]

    def judge(cands: list[dict[str, Any]]) -> dict[str, Any]:
        if not cands:
            return {"status": "none", "candidates": []}
        lead = cands[0]["score"] - (cands[1]["score"] if len(cands) > 1 else 0.0)
        status = "confident" if cands[0]["score"] >= r["min_score"] and lead >= r["margin"] else "ambiguous"
        return {"status": status, "candidates": cands[:r["max_candidates"]], "lead": round(lead, 4)}

    out = judge(rank_goals(c, text, top_n=max(r["max_candidates"], 5)))
    if out["status"] != "confident":
        # not settled by goal names and careers: let the goals' own topics speak ("video editing" -> Creator Economy)
        out = judge(rank_goals(c, text, top_n=max(r["max_candidates"], 5), via_topics=True))
    return out


def category_options(c: psycopg.Connection, category: str, text: str, limit: int = 8) -> list[dict[str, Any]]:
    cat = CATEGORIES.get(category) or {"tags": None, "seed": category}
    q = " ".join(x for x in (text, cat["seed"]) if x)
    out = rank_goals(c, q, top_n=limit, tags=cat["tags"])
    if len(out) < limit:  # top up with the category's goals in name order, so the list is never empty
        have = {g["concept_ref"] for g in out}
        for ref, g in sorted(_goal_rows(c).items(), key=lambda kv: kv[1]["label"]):
            if len(out) >= limit:
                break
            if ref in have or (cat["tags"] and not (set((g["detail"] or {}).get("tags", [])) & cat["tags"])):
                continue
            out.append({"concept_ref": ref, "goal_id": g["engine_id"], "name": g["label"], "kind": g["kind"],
                        "score": 0.0, "why": [{"category": category}]})
    return out


def professions(c: psycopg.Connection, text: str, n: int) -> list[dict[str, Any]]:
    return [{"concept_ref": h["concept_ref"], "career_id": h["engine_id"], "name": h["label"],
             "score": round(float(h["score"]), 4), "why": h["via"] or []}
            for h in SIM.match(c, text, ["career"], top_n=n)]


def goals_from_careers(c: psycopg.Connection, career_refs: list[str], limit: int) -> list[dict[str, Any]]:
    goals = _goal_rows(c)
    out = []
    for g in SIM.neighbors(c, career_refs, GOAL_KINDS, limit=limit * 4):
        if g["concept_ref"] in goals:
            out.append({"concept_ref": g["concept_ref"], "goal_id": g["engine_id"], "name": g["label"],
                        "kind": g["kind"], "score": round(float(g["score"]), 4), "why": g["via"][:3]})
    return out[:limit]


# ---------------------------------------------------------------- advantages / disadvantages
def _weeks_until(window: Optional[str], weeks_per_term: int) -> Optional[int]:
    return {"this_term": weeks_per_term // 2, "one_year": 2 * weeks_per_term + 8, "two_years": 4 * weeks_per_term + 16,
            "graduation": None}.get(window or "", None)


def pros_cons(c: psycopg.Connection, kb: Any, goal_id: str, state: dict[str, Any], claims: list[Any],
              interest_scores: dict[str, float], cfg: dict[str, Any]) -> dict[str, Any]:
    model = A.requirement_model(kb, goal_id, cfg)
    outs = A.assess_outcomes(model, claims)
    pros, cons = [], []
    # interest fit
    s = interest_scores.get(goal_id)
    if s is not None and s > 0:
        pros.append({"code": "interest_fit", "text": "Close to the interests and activities you told me about",
                     "basis": {"similarity": round(s, 3)}})
    # skill fit
    covered = sum(o["weight"] for o in outs if o["evidence_label"] != "unknown")
    if outs:
        txt = f"You already have some evidence for skills worth {round(100 * covered)}% of this goal"
        (pros if covered >= 0.4 else cons).append({
            "code": "skill_fit", "text": txt if covered >= 0.4 else
            f"Most of this goal's skills are new for you (evidence for {round(100 * covered)}% of its weight)",
            "basis": {"covered_weight": round(covered, 3)}})
        missing = [o["name"] for o in outs if o["essential"] and o["evidence_label"] == "unknown"]
        if missing:
            cons.append({"code": "essential_gaps", "text": "Essential skills with no evidence yet: " +
                         ", ".join(missing[:4]) + (" ..." if len(missing) > 4 else ""), "basis": {"skills": missing}})
    else:
        cons.append({"code": "no_requirements", "text": "This goal has no skill requirements in our catalogue yet, so "
                     "readiness cannot be measured", "basis": {}})
    # time: study hours to close the gaps vs committed hours. A skill takes the study hours of the topics that
    # teach it up to the goal's level (the planner's own source, D112), less what the student already has
    req = cfg["requirements"]
    need_h = 0.0
    for o in outs:
        hours = sum(t.study_hours for t in kb.competency.topics
                    if any(x.skill_id == o["skill_id"] and x.target_level <= o["target_level"] for x in t.teaches))
        need_h += hours * max(0.0, 1.0 - (o["attainment"] or 0.0))
    hours = ((state.get("constraints") or {}).get("hours_per_week"))
    weeks = _weeks_until((state.get("goal") or {}).get("target_window"), req["weeks_per_term"])
    if hours is not None and need_h > 0:
        if hours <= 0:
            cons.append({"code": "time", "text": f"Needs roughly {round(need_h)} study hours and you have no weekly "
                         "time free right now", "basis": {"hours_needed": round(need_h), "hours_per_week": hours}})
        else:
            wk = need_h / hours
            basis = {"hours_needed": round(need_h), "hours_per_week": hours, "weeks_needed": round(wk)}
            if weeks is not None and wk > weeks:
                cons.append({"code": "time", "text": f"About {round(wk)} weeks at your {hours} h/week, longer than "
                             f"your target window (~{weeks} weeks)", "basis": {**basis, "weeks_available": weeks}})
            else:
                pros.append({"code": "time", "text": f"About {round(wk)} weeks of study at your {hours} h/week",
                             "basis": basis})
    # content coverage, from the recommender's own source report
    cov = (((getattr(kb, "sources", None) or {}).get("coverage") or {}).get("goals") or {}).get(goal_id)
    if cov is not None:
        if cov.get("essential") and cov.get("with_content", 0) < cov["essential"]:
            cons.append({"code": "content", "text": f"Study content in our catalogue covers {cov.get('with_content', 0)} "
                         f"of its {cov['essential']} essential skills so far", "basis": cov})
        elif cov.get("essential"):
            pros.append({"code": "content", "text": "Our catalogue has study content for all its essential skills",
                         "basis": cov})
    # placement insights, quoted by id
    quotes = []
    if goal_id.startswith("track:"):
        for r in c.execute("SELECT insight_id, kind, claim_strength, text FROM kb.v_track_insight WHERE track_id = %s "
                           "ORDER BY insight_id LIMIT %s", (goal_id.split(":", 1)[1],
                                                            cfg["suggestions"]["insight_quotes"])):
            quotes.append({"insight_id": r["insight_id"], "kind": r["kind"], "claim_strength": r["claim_strength"],
                           "text": r["text"]})
    return {"advantages": pros, "disadvantages": cons, "insights": quotes,
            "note": "Computed from your answers and our catalogue; not a probability of success."}
