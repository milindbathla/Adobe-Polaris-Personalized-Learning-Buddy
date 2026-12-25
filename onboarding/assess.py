"""Requirement model, evidence, readiness and diagnostic selection (skill file sections 5, 6, 9, 10, 12, 13).

Pure code over the session state and the engine KB. Nothing here guesses: a missing score stays ``None``, a
self-confidence is never turned into a score, and every weight set and score map carries its version.
"""
from __future__ import annotations

import hashlib
from typing import Any, Optional

import psycopg

from .models import EvidenceClaim

LABEL_RANK = {"unknown": 0, "self_declared": 1, "backed": 2, "verified": 3}


def _branch(kind: str) -> str:
    """Primary branch of a skill by its engine kind (skill file section 4). HARD / COURSE skills are technical
    theory (B3) until practical evidence exists; NONCOURSE is non-technical theory (B5); SOFT is practical
    non-technical (B6). Provisional: the engine KB does not split theory and practice per skill."""
    return {"HARD": "B3", "COURSE": "B3", "NONCOURSE": "B5", "SOFT": "B6"}.get(kind, "B3")


def engine_skills(kb: Any) -> dict[str, Any]:
    return {s.id: s for s in kb.competency.skills}


def goal_profile(kb: Any, goal_id: str) -> Optional[Any]:
    return next((g for g in kb.competency.goal_profiles if g.id == goal_id), None)


def concept_skill_ids(concept: dict[str, Any], known: dict[str, Any]) -> list[str]:
    """A skill concept (entity-index row) -> the engine skill ids it stands for."""
    ids = [concept.get("engine_id")] + [m.get("id") for m in (concept.get("detail") or {}).get("members", []) or []]
    out = []
    for i in ids:
        if i and i in known and i not in out:
            out.append(i)
    return out


# ---------------------------------------------------------------- requirement model
def requirement_model(kb: Any, goal_id: str, cfg: dict[str, Any]) -> dict[str, Any]:
    r = cfg["requirements"]
    g = goal_profile(kb, goal_id)
    known = engine_skills(kb)
    if g is None:
        return {"weight_set_id": None, "weight_set_version": None, "weight_status": "unavailable", "outcomes": [],
                "skills": []}
    raw = []
    for req in g.requirements:
        w = (r["essential_weight"] if req.essential else r["optional_weight"]) * max(req.target_level, 0.0)
        if w > 0:
            raw.append((req, w))
    total = sum(w for _, w in raw)
    outcomes = []
    for req, w in raw:
        sk = known.get(req.skill_id)
        outcomes.append({
            "outcome_id": req.skill_id, "skill_id": req.skill_id, "name": sk.name if sk else req.skill_id,
            "branch": _branch(sk.kind if sk else ""), "essential": req.essential,
            "target_level": req.target_level, "weight": w / total if total else 0.0,
            "tau": 100.0 * req.target_level / cfg["evidence"]["target_scale_max"],
            "source": f"kb goal profile {goal_id}", "applicability": "active",
        })
    outcomes.sort(key=lambda o: (-o["weight"], o["skill_id"]))
    check = sum(o["weight"] for o in outcomes)
    return {"goal_id": goal_id, "goal_name": g.name, "weight_set_id": r["weight_set_id"],
            "weight_set_version": r["weight_set_version"], "weight_status": "provisional",
            "weight_sum": round(check, 9), "outcomes": outcomes, "gates": [], "proposed_additions": []}


# ---------------------------------------------------------------- evidence
def _cid(*parts: str) -> str:
    return "ev_" + hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def course_skills(c: psycopg.Connection, codes: list[str], min_weight: float) -> dict[str, list[tuple[str, float]]]:
    if not codes:
        return {}
    out: dict[str, list[tuple[str, float]]] = {}
    for r in c.execute("SELECT course_code, skill_id, max(weight) AS w FROM kb.v_course_skill "
                       "WHERE course_code = ANY(%s) GROUP BY course_code, skill_id", (codes,)).fetchall():
        w = float(r["w"] or 0)
        if w >= min_weight:
            out.setdefault(r["course_code"], []).append((r["skill_id"], w))
    return out


def build_claims(c: psycopg.Connection, session_id: str, state: dict[str, Any], kb: Any, cfg: dict[str, Any]
                 ) -> list[EvidenceClaim]:
    known = engine_skills(kb)
    ev = cfg["evidence"]
    gs = ev["grade_scale"]
    claims: dict[str, EvidenceClaim] = {}

    def add(cl: EvidenceClaim) -> None:
        claims[cl.claim_id] = cl

    # grades: backed evidence for the skills a completed course maps to (explicit map and versioned scale only)
    ledger = (state.get("ledger") or {}).get("courses") or []
    completed = [r for r in ledger if r.get("status") == "completed" and r.get("grade")]
    cmap = course_skills(c, [r["code"] for r in completed], ev["course_skill_min_weight"])
    for r in completed:
        pts = gs["points"].get(r["grade"])
        for sid, w in cmap.get(r["code"], []):
            if sid not in known:
                continue
            add(EvidenceClaim(
                claim_id=_cid(session_id, "grade", r["code"], r.get("term", ""), sid), skill_id=sid,
                branch=_branch(known[sid].kind), source_kind="grade",
                label="backed" if pts is not None else "unknown", score=float(pts) if pts is not None else None,
                source_ref=f"course:{r['code']}", independence_group=f"transcript:{r['code']}:{r.get('term', '')}",
                evidence_strength="graded",
                detail={"grade": r["grade"], "term": r.get("term", ""), "course_skill_weight": round(w, 4),
                        "score_map": gs["version"], "limits": "course grade: completion and exposure; not "
                        "independent practical execution"}))

    # resume: self-declared, one independence group per item
    res = (state.get("extraction") or {}).get("resume") or {}
    kind_by_section = {"projects": "resume_project", "experience": "internship", "por": "por",
                       "activities": "activity", "achievements": "resume_skill", "skills": "resume_skill",
                       "other": "resume_skill"}
    for i, item in enumerate(res.get("items") or []):
        sk_kind = kind_by_section.get(item.get("section"), "resume_skill")
        for h in item.get("skills") or []:
            for sid in concept_skill_ids({"engine_id": h.get("engine_id"), "detail": h.get("detail") or {}}, known) \
                    or concept_skill_ids_from_ref(c, h.get("concept_ref"), known):
                add(EvidenceClaim(
                    claim_id=_cid(session_id, "resume", str(i), sid), skill_id=sid, branch=_branch(known[sid].kind),
                    source_kind=sk_kind, label="self_declared", source_ref=f"resume:item{i}",
                    independence_group=f"resume:item{i}", evidence_strength="self_declared",
                    detail={"section": item.get("section"), "matched": h.get("matched"),
                            "has_output_link": bool(item.get("has_output_link")),
                            "limits": "resume claim; a linked output cannot be inspected offline"}))

    # self-confidence ratings (skill file section 9): kept as self_confidence, score stays None
    for sid, x in ((state.get("skills") or {}).get("confidence") or {}).items():
        if sid in known:
            add(EvidenceClaim(
                claim_id=_cid(session_id, "self", sid), skill_id=sid, branch=_branch(known[sid].kind),
                source_kind="self_report", label="self_declared", self_confidence=float(x),
                source_ref=f"question:skill_confidence:{sid}", independence_group=f"self:{sid}",
                evidence_strength="self_declared"))
    for sid in (state.get("skills") or {}).get("known") or []:
        if sid in known and sid not in ((state.get("skills") or {}).get("confidence") or {}):
            add(EvidenceClaim(
                claim_id=_cid(session_id, "self", sid), skill_id=sid, branch=_branch(known[sid].kind),
                source_kind="self_report", label="self_declared", source_ref="question:skills_known",
                independence_group=f"self:{sid}", evidence_strength="self_declared"))

    # diagnostic: validated bank items answered here
    for a in (state.get("diagnostic") or {}).get("attempts") or []:
        sid = a["skill_id"]
        if sid in known:
            add(EvidenceClaim(
                claim_id=_cid(session_id, "diag", a["item_id"]), skill_id=sid, branch=_branch(known[sid].kind),
                source_kind="diagnostic", label=cfg["diagnostic"]["bank_label"] if a["correct"] else "backed",
                score=100.0 if a["correct"] else 0.0, source_ref=f"item:{a['item_id']}",
                independence_group=f"item:{a['item_id']}", evidence_strength="assessed",
                detail={"bloom_level": a.get("bloom_level"), "format": a.get("format"),
                        "limits": "one bank item: narrow scope"}))
    return sorted(claims.values(), key=lambda x: x.claim_id)


_REF_CACHE: dict[str, list[str]] = {}


def concept_skill_ids_from_ref(c: psycopg.Connection, ref: Optional[str], known: dict[str, Any]) -> list[str]:
    if not ref:
        return []
    if ref not in _REF_CACHE:
        row = c.execute("SELECT engine_id, detail FROM kb.concept WHERE concept_ref = %s", (ref,)).fetchone()
        _REF_CACHE[ref] = [] if row is None else [row["engine_id"]] + [
            m.get("id") for m in (row["detail"] or {}).get("members", []) or []]
    return [i for i in dict.fromkeys(_REF_CACHE[ref]) if i in known]


# ---------------------------------------------------------------- outcome assessment and readiness
def assess_outcomes(model: dict[str, Any], claims: list[EvidenceClaim]) -> list[dict[str, Any]]:
    by_skill: dict[str, list[EvidenceClaim]] = {}
    for cl in claims:
        by_skill.setdefault(cl.skill_id, []).append(cl)
    out = []
    for o in model.get("outcomes", []):
        cs = by_skill.get(o["skill_id"], [])
        label = max((cl.label for cl in cs), key=lambda l: LABEL_RANK[l], default="unknown")
        diag = [cl.score for cl in cs if cl.source_kind == "diagnostic" and cl.score is not None]
        grades = [cl.score for cl in cs if cl.source_kind == "grade" and cl.score is not None]
        # a current direct assessment is not diluted by older grades (skill file section 12)
        scored = diag or grades
        score = round(sum(scored) / len(scored), 2) if scored else None
        sc = next((cl.self_confidence for cl in cs if cl.self_confidence is not None), None)
        att = min(score / o["tau"], 1.0) if score is not None and o["tau"] > 0 else None
        out.append({
            "outcome_id": o["outcome_id"], "skill_id": o["skill_id"], "name": o["name"], "branch": o["branch"],
            "weight": o["weight"], "essential": o["essential"], "target_level": o["target_level"], "tau": o["tau"],
            "score": score, "attainment": None if att is None else round(att, 4), "evidence_label": label,
            "self_confidence": sc, "evidence_ids": [cl.claim_id for cl in cs],
            "aggregation": "mean of diagnostic scores, else mean of grade scores (onboarding.v1)",
            "gap": None if att is None else round(o["weight"] * (1 - att), 6),
        })
    return out


def readiness(outcomes: list[dict[str, Any]], cfg: dict[str, Any]) -> dict[str, Any]:
    scored = [o for o in outcomes if o["attainment"] is not None]
    r_lower = sum(o["weight"] * o["attainment"] for o in scored)
    u = sum(o["weight"] for o in outcomes if o["attainment"] is None)
    assessed = sum(o["weight"] for o in scored)
    verified = sum(o["weight"] for o in outcomes if o["evidence_label"] == "verified")
    if not outcomes:
        status = "not_yet_assessed"
    elif not scored:
        status = "not_yet_assessed"
    else:
        status = "provisional"  # no readiness bands are configured, so no band is claimed (skill file section 12)
    return {"status": status, "supported_attainment": round(r_lower, 4) if scored else None,
            "missing_evidence_upper_bound": round(min(1.0, r_lower + u), 4) if outcomes else None,
            "assessed_goal_weight": round(assessed, 4), "verified_goal_weight": round(verified, 4),
            "evidence_confidence": None, "eligibility_status": "no_gates_established",
            "coverage_note": (f"{sum(1 for o in outcomes if o['evidence_label'] != 'unknown')} of {len(outcomes)} "
                              f"goal skills have some evidence; {round(100 * assessed)}% of the goal weight has a "
                              f"score"),
            "below_min_coverage": assessed < cfg["evidence"]["readiness_min_coverage"]}


def select_diagnostic(outcomes: list[dict[str, Any]], cfg: dict[str, Any]) -> dict[str, Any]:
    """Reserve slots for essential skills with no evidence, then fill by D_k = w_k x (1 - self_confidence_k).
    A skill whose backed score already meets its target is skipped."""
    lim = cfg["diagnostic"]["skill_limit"]
    chosen: list[tuple[str, str]] = []
    unknown = sorted([o for o in outcomes if o["essential"] and o["evidence_label"] == "unknown"],
                     key=lambda o: (-o["weight"], o["skill_id"]))
    for o in unknown[:lim]:
        chosen.append((o["skill_id"], f"goal-critical, no evidence (weight {o['weight']:.3f})"))
    claimed = []
    for o in outcomes:
        if any(o["skill_id"] == s for s, _ in chosen):
            continue
        if o["attainment"] is not None and o["attainment"] >= 1.0:
            continue
        if o["self_confidence"] is not None:
            d = o["weight"] * (1 - o["self_confidence"])
            claimed.append((d, o))
        elif o["evidence_label"] == "unknown":
            claimed.append((o["weight"] * 0.5, o))  # unknown evidence rule: no confidence is not zero confidence
    claimed.sort(key=lambda x: (-x[0], -x[1]["weight"], x[1]["skill_id"]))
    for d, o in claimed:
        if len(chosen) >= lim:
            break
        chosen.append((o["skill_id"], f"D_k = {d:.4f}"))
    return {"selected_skill_ids": [s for s, _ in chosen], "selection_reasons": [r for _, r in chosen],
            "question_limit": cfg["diagnostic"]["question_limit"]}


def priorities(outcomes: list[dict[str, Any]], n: int = 3) -> list[dict[str, Any]]:
    gaps = [{"type": "capability_gap", "affected_ids": [o["skill_id"]], "basis": o["gap"],
             "reason": f"{o['name']}: score {o['score']} against target {o['tau']:.0f}",
             "resolving_action": "study and re-assess"} for o in outcomes if o["gap"]]
    needs = [{"type": "assessment_need", "affected_ids": [o["skill_id"]], "basis": round(o["weight"], 6),
              "reason": f"{o['name']} is {'essential' if o['essential'] else 'useful'} for the goal and has no score "
                        f"yet ({o['evidence_label']})", "resolving_action": "short diagnostic or course evidence"}
             for o in outcomes if o["attainment"] is None]
    ranked = sorted(gaps, key=lambda p: -p["basis"]) + sorted(needs, key=lambda p: -p["basis"])
    return ranked[:n]
