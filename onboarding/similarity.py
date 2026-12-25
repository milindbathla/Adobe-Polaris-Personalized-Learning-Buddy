"""Similarity in Postgres, with no model call (onboarding/DESIGN.md section 3).

``build_index`` copies the vectors already stored by the embed runs (entity index, careers, faculty interest labels,
NPTEL courses) into ``kb.concept`` and precomputes ``kb.concept_neighbor``: the best neighbours of every concept per
target kind. Cosine runs here, once, with numpy over stored vectors; nothing is embedded.

``match`` and ``mentions`` are thin wrappers over the SQL functions ``kb.concept_match`` and
``kb.concept_mentions`` (migration 0015), which do the query-time work inside the database.
"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from typing import Any, Iterable, Optional

import numpy as np
import psycopg
from psycopg.rows import dict_row

from . import config as C

TARGET_KINDS = ("goal", "track", "career", "skill", "course", "topic", "research_area", "nptel_course")
_ENTITY_KIND = {"goal": "goal", "track": "track", "role_track": "track", "career": "career", "skill": "skill", "course": "course",
                "topic": "topic"}


def _norm(t: str) -> str:
    import re
    return " " + " ".join(re.sub(r"[^a-z0-9+#]+", " ", (t or "").lower()).split()) + " "


# ---------------------------------------------------------------- build
def _concepts(c: psycopg.Connection, model: str, kb: Any) -> tuple[list[dict[str, Any]], dict[str, list[float]]]:
    rows: dict[str, dict[str, Any]] = {}
    vecs: dict[str, list[float]] = {}

    def add(ref: str, kind: str, engine_id: str, label: str, body: str = "", aliases: Iterable[str] = (),
            detail: Optional[dict[str, Any]] = None, vec: Optional[list[float]] = None) -> None:
        if not label or not label.strip():
            return
        r = rows.get(ref)
        if r is None:
            r = rows[ref] = {"concept_ref": ref, "kind": kind, "engine_id": engine_id, "label": label.strip(),
                             "body": body or "", "aliases": [], "detail": dict(detail or {})}
        for a in aliases:
            a = (a or "").strip()
            if a and a.lower() != r["label"].lower() and a not in r["aliases"]:
                r["aliases"].append(a)
        if vec is not None and ref not in vecs:
            vecs[ref] = list(vec)

    # entity index: goals, tracks, careers, skills, courses, topics
    emb = {r["entity_ref"]: r["vector"] for r in c.execute(
        "SELECT entity_ref, vector FROM kb.entity_embedding WHERE model = %s", (model,))}
    for r in c.execute("SELECT entity_ref, entity_type, label, aliases, detail FROM kb.entity_search"):
        kind = _ENTITY_KIND.get(r["entity_type"])
        if kind is None:
            continue
        eid = r["entity_ref"].split(":", 1)[1]
        if kind == "track":
            eid = "track:" + eid
        add(f"{kind}:{eid}", kind, eid, r["label"], aliases=r["aliases"] or [], detail=r["detail"] or {},
            vec=emb.get(r["entity_ref"]))

    # careers: description as body (the entity row has only the name)
    for r in c.execute("SELECT career_id, name, description, aliases FROM kb.career WHERE invalid_at IS NULL"):
        add(f"career:{r['career_id']}", "career", r["career_id"], r["name"], body=r["description"] or "",
            aliases=r["aliases"] or [])
        rows[f"career:{r['career_id']}"]["body"] = r["description"] or ""
    cemb = {(r["owner_kind"], r["owner_id"]): r["vector"] for r in c.execute(
        "SELECT owner_kind, owner_id, vector FROM kb.career_embedding WHERE model = %s", (model,))}
    for (k, oid), v in cemb.items():
        if k == "career" and f"career:{oid}" in rows:
            vecs.setdefault(f"career:{oid}", list(v))
    # career signals: what a student says or does
    for r in c.execute("SELECT signal_id, kind, text, career_id FROM kb.career_signal WHERE invalid_at IS NULL"):
        add(f"signal:{r['signal_id']}", "signal", r["signal_id"], r["text"][:160], body=r["text"],
            detail={"signal_kind": r["kind"], "career_id": r["career_id"]}, vec=cemb.get(("signal", r["signal_id"])))

    # research areas: faculty interest labels only (never faculty names)
    femb = {r["owner_id"]: r["vector"] for r in c.execute(
        "SELECT owner_id, vector FROM kb.faculty_embedding WHERE owner_kind = 'interest' AND model = %s", (model,))}
    for r in c.execute("SELECT interest_key, min(label) AS label, count(DISTINCT faculty_id) AS n "
                       "FROM kb.faculty_interest WHERE invalid_at IS NULL GROUP BY interest_key"):
        add(f"research_area:{r['interest_key']}", "research_area", r["interest_key"], r["label"],
            detail={"faculty_count": r["n"]}, vec=femb.get(r["interest_key"]))

    # NPTEL courses
    nemb = {r["owner_id"]: r["vector"] for r in c.execute(
        "SELECT owner_id, vector FROM kb.nptel_embedding WHERE owner_kind = 'course' AND model = %s", (model,))}
    for r in c.execute("SELECT course_id, title, department FROM kb.nptel_course WHERE invalid_at IS NULL"):
        add(f"nptel_course:{r['course_id']}", "nptel_course", r["course_id"], r["title"],
            detail={"department": r["department"]}, vec=nemb.get(r["course_id"]))

    # engine goals the entity index lacks (survey:* merges) and goal -> requirement skills
    if kb is not None:
        skill_ref = _skill_refs(rows)
        for g in kb.competency.goal_profiles:
            kind = "track" if g.id.startswith("track:") else "goal"
            ref = f"{kind}:{g.id}"
            req = [skill_ref.get(r.skill_id) for r in g.requirements]
            req = [r for r in req if r]
            add(ref, kind, g.id, g.name, detail={"tags": list(g.tags), "requirements": [
                {"skill_id": r.skill_id, "target_level": r.target_level, "essential": r.essential}
                for r in g.requirements]})
            rows[ref]["detail"]["requirements"] = [
                {"skill_id": r.skill_id, "target_level": r.target_level, "essential": r.essential}
                for r in g.requirements]
            rows[ref]["detail"]["engine_goal"] = True
            rows[ref]["detail"].setdefault("tags", list(g.tags))
            # No stored vector (the survey:* merges): no vector edges. A mean of the requirement skills' vectors was
            # tried and made these goals hubs, close to every query; they are reached through their words and
            # their requirement skills instead.
    return list(rows.values()), vecs


def _skill_refs(rows: dict[str, dict[str, Any]]) -> dict[str, str]:
    """engine skill id -> concept ref (an entity-index skill row may group cs_ / nc_ / rubric members)."""
    out: dict[str, str] = {}
    for ref, r in rows.items():
        if r["kind"] != "skill":
            continue
        out.setdefault(r["engine_id"], ref)
        for m in (r["detail"] or {}).get("members", []) or []:
            out.setdefault(m.get("id"), ref)
    return out


def _load_aliases() -> dict[str, list[str]]:
    if not C.ALIASES.exists():
        return {}
    data = json.loads(C.ALIASES.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def build_index(conninfo: str, *, kb: Any = None, cfg: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Rebuild kb.concept and kb.concept_neighbor in one transaction. Returns counts and what was skipped."""
    cfg = cfg or C.thresholds()["similarity"]
    model, k = cfg["model"], int(cfg["neighbors_per_kind"])
    t0 = time.time()
    with psycopg.connect(conninfo, row_factory=dict_row) as c:
        if kb is None:
            from recommendation_system.src.pg_store import PgStore
            st = PgStore(conninfo)
            try:
                kb = st.load_kb()
            finally:
                st.close()
        rows, vecs = _concepts(c, model, kb)
        by_ref = {r["concept_ref"]: r for r in rows}

        # curated aliases (python -> programming, ...): attached to the skill concept that owns the engine id
        skill_ref = _skill_refs(by_ref)
        unknown_alias = []
        for sid, terms in _load_aliases().items():
            ref = skill_ref.get(sid)
            if ref is None:
                unknown_alias.append(sid)
                continue
            for t in terms:
                if t not in by_ref[ref]["aliases"]:
                    by_ref[ref]["aliases"].append(t)

        # neighbours per target kind, from stored vectors only. Raw cosines of one model sit in a narrow band, so
        # the stored sim is rescaled from [sim_lo, sim_hi] to [0, 1]; pairs below sim_lo are not stored.
        lo, hi = float(cfg["sim_lo"]), float(cfg["sim_hi"])
        refs = [r for r in by_ref if r in vecs]
        edges: list[tuple[str, str, str, float, Optional[float], str]] = []
        if refs:
            M = np.asarray([vecs[r] for r in refs], dtype=np.float32)
            M /= np.maximum(np.linalg.norm(M, axis=1, keepdims=True), 1e-9)
            kinds = np.asarray([by_ref[r]["kind"] for r in refs])
            for tk in TARGET_KINDS:
                idx = np.nonzero(kinds == tk)[0]
                if idx.size == 0:
                    continue
                T = M[idx]
                kk = min(k, idx.size)
                for start in range(0, len(refs), 1024):
                    S = M[start:start + 1024] @ T.T
                    top = np.argpartition(-S, kk - 1, axis=1)[:, :kk] if kk < idx.size else                         np.tile(np.arange(idx.size), (S.shape[0], 1))
                    for i in range(S.shape[0]):
                        src = refs[start + i]
                        for j in top[i]:
                            dst = refs[idx[j]]
                            raw = float(S[i, j])
                            if dst != src and raw > lo:
                                cal = min((raw - lo) / (hi - lo), 1.0)
                                edges.append((src, dst, tk, round(cal, 4), round(raw, 4), "vector"))
        # curated edges: a signal points at its career (the source row says so); a skill at the goals requiring it,
        # damped by how many goals require it, so a skill every goal lists does not pull every goal in
        cur = C.thresholds()["similarity"] if "curated" not in cfg else cfg
        req_by_skill: dict[str, list[tuple[str, str, bool]]] = defaultdict(list)
        for r in rows:
            if r["kind"] == "signal":
                dst = f"career:{r['detail'].get('career_id')}"
                if dst in by_ref:
                    edges.append((r["concept_ref"], dst, "career", 1.0, None, "curated"))
            if r["kind"] in ("goal", "track"):
                for req in r["detail"].get("requirements", []) or []:
                    sref = skill_ref.get(req["skill_id"])
                    if sref:
                        req_by_skill[sref].append((r["concept_ref"], r["kind"], bool(req.get("essential"))))
        for sref, goals in req_by_skill.items():
            damp = 1.0 / np.sqrt(len({g for g, _, _ in goals}))
            for gref, gkind, ess in goals:
                w = (cur["curated"]["essential"] if ess else cur["curated"]["optional"]) * damp
                edges.append((sref, gref, gkind, round(float(w), 4), None, "curated"))
        # a curated edge wins over a vector edge on the same pair
        best: dict[tuple[str, str], tuple[str, str, str, float, Optional[float], str]] = {}
        for e in edges:
            key = (e[0], e[1])
            if key not in best or (e[5] == "curated" and best[key][5] != "curated") or                     (e[5] == best[key][5] and e[3] > best[key][3]):
                best[key] = e

        with c.transaction():
            c.execute("DELETE FROM kb.concept_neighbor")
            c.execute("DELETE FROM kb.concept")
            c.execute("DELETE FROM kb.concept_lexeme")
            with c.cursor().copy("COPY kb.concept (concept_ref, kind, engine_id, label, body, aliases, norm_label, "
                                 "norm_aliases, tsv, detail, model, has_vector) FROM STDIN") as cp:
                for r in rows:
                    cp.write_row((r["concept_ref"], r["kind"], r["engine_id"], r["label"], r["body"], r["aliases"],
                                  _norm(r["label"]), [_norm(a) for a in r["aliases"]], "", json.dumps(r["detail"]),
                                  model if r["concept_ref"] in vecs else None, r["concept_ref"] in vecs))
            c.execute("UPDATE kb.concept SET tsv = setweight(to_tsvector('english', label), 'A') || "
                      "setweight(to_tsvector('english', array_to_string(aliases, ' ')), 'A') || "
                      "setweight(to_tsvector('english', left(body, 2000)), 'B'), "
                      "label_lexemes = tsvector_to_array(to_tsvector('english', label))")
            c.execute("INSERT INTO kb.concept_lexeme (lexeme, df) SELECT word, ndoc FROM "
                      "ts_stat('SELECT tsv FROM kb.concept')")
            with c.cursor().copy("COPY kb.concept_neighbor (src_ref, dst_ref, dst_kind, sim, raw_sim, source) "
                                 "FROM STDIN") as cp:
                for e in best.values():
                    cp.write_row(e)
        counts = defaultdict(int)
        for r in rows:
            counts[r["kind"]] += 1
        return {"concepts": dict(counts), "with_vector": len(refs), "edges": len(best), "model": model,
                "unknown_alias_skills": unknown_alias, "seconds": round(time.time() - t0, 1)}


# ---------------------------------------------------------------- query time (SQL)
def strip_filler(q: str, cfg: dict[str, Any]) -> str:
    """Drop words that say how the student feels about something, not what it is ("I really love ..."), so they
    take no share of the query's weight."""
    import re
    filler = set(cfg.get("query_filler") or [])
    words = re.findall(r"[\w+#'-]+|[^\w\s]", q or "")
    return " ".join(w for w in words if w.lower() not in filler).strip()


def match(c: psycopg.Connection, q: str, kinds: Iterable[str], *, top_n: int = 10,
          anchor_kinds: Optional[Iterable[str]] = None, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    s = cfg or C.thresholds()["similarity"]
    q = strip_filler(q, s)
    if not q:
        return []
    cur = c.cursor(row_factory=dict_row)
    return list(cur.execute(
        "SELECT concept_ref, kind, engine_id, label, score, via FROM kb.concept_match(%s::text, %s::text[], %s::int, "
        "%s::int, %s::real, %s::real, %s::real, %s::int, %s::text[])",
        (q[:2000], list(kinds), top_n, s["anchor_n"], s["anchor_min"], s["trgm_min"], s["hit_bonus"],
         s["max_bonus_hits"], list(anchor_kinds) if anchor_kinds else None)))


def mentions(c: psycopg.Connection, text: str, kinds: Iterable[str], *, min_len: int = 3) -> list[dict[str, Any]]:
    if not (text or "").strip():
        return []
    cur = c.cursor(row_factory=dict_row)
    return list(cur.execute("SELECT concept_ref, kind, engine_id, label, matched FROM kb.concept_mentions(%s::text, %s::text[], %s::int)",
                            (text[:4000], list(kinds), min_len)))


def neighbors(c: psycopg.Connection, refs: Iterable[str], kinds: Iterable[str], *, limit: int = 10
              ) -> list[dict[str, Any]]:
    """Targets reached from known concepts (a chosen career -> goals), best similarity first."""
    refs = list(refs)
    if not refs:
        return []
    cur = c.cursor(row_factory=dict_row)
    return list(cur.execute(
        "SELECT n.dst_ref AS concept_ref, c.kind, c.engine_id, c.label, max(n.sim) AS score, "
        "       jsonb_agg(jsonb_build_object('anchor', n.src_ref, 'sim', n.sim) ORDER BY n.sim DESC) AS via "
        "  FROM kb.concept_neighbor n JOIN kb.concept c ON c.concept_ref = n.dst_ref "
        " WHERE n.src_ref = ANY(%s) AND n.dst_kind = ANY(%s) "
        " GROUP BY n.dst_ref, c.kind, c.engine_id, c.label ORDER BY score DESC, n.dst_ref LIMIT %s",
        (refs, list(kinds), limit)))


def index_status(c: psycopg.Connection) -> dict[str, Any]:
    cur = c.cursor(row_factory=dict_row)
    n = cur.execute("SELECT count(*) AS n, count(*) FILTER (WHERE has_vector) AS v FROM kb.concept").fetchone()
    e = cur.execute("SELECT count(*) AS n FROM kb.concept_neighbor").fetchone()
    return {"concepts": n["n"], "with_vector": n["v"], "edges": e["n"]}
