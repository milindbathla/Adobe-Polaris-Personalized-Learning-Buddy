"""Read-only search over the faculty research-interest map (kb.v_faculty, kb.faculty_interest, kb.faculty_embedding,
kb.academic_unit; migration 0008 / 0038).

Used by ``orchestrator.retrieval.tools.faculty_search`` (and exposed via ``agent_gateway.knowledge_tools`` /
``knowledge.answer`` with ``ask_type="FACULTY"``) so retrieval and chat_agent return the same grounded facts.
All professor identities in the DB are currently anonymized (``prof_XXXX``), and course-to-instructor mappings do
not exist in ``kb.offering``; both constraints are reported explicitly in the returned payload.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Optional

from .db import KBReader

PROF_ID_RX = re.compile(r"\b(?:prof|fac)_(\d{3,5})\b", re.I)  # an exact id format


def _units(reader: KBReader) -> list[dict[str, Any]]:
    rows, _ = reader.rows(
        "SELECT unit_code, name, grouping, research_areas FROM kb.academic_unit "
        "WHERE invalid_at IS NULL ORDER BY unit_code",
        cap=100,
    )
    return rows


def find_department(reader: KBReader, dept: Optional[str]) -> Optional[str]:
    """The unit_code for the department the model named: its unit code or its exact unit name (any case)."""
    raw = (dept or "").strip().lower()
    if not raw:
        return None
    for u in _units(reader):
        if raw in (u["unit_code"].lower(), (u["name"] or "").lower()):
            return u["unit_code"]
    return None


def _has_tables(reader: KBReader) -> bool:
    rows, _ = reader.rows(
        "SELECT to_regclass('kb.v_faculty') IS NOT NULL AS has_vf, "
        "to_regclass('kb.faculty_interest') IS NOT NULL AS has_fi, "
        "to_regclass('kb.academic_unit') IS NOT NULL AS has_au",
        cap=1,
    )
    r = rows[0] if rows else {}
    return bool(r.get("has_vf") and r.get("has_fi") and r.get("has_au"))


def _dept_filter_sql(dept: Optional[str]) -> tuple[str, list[Any]]:
    if not dept:
        return "", []
    return " AND (f.unit_code = %s OR f.also_listed ? %s)", [dept, dept]


def _faculty_vectors(reader: KBReader, model: str) -> list[dict[str, Any]]:
    try:
        return reader.bulk(
            "SELECT owner_id AS faculty_id, vector FROM kb.faculty_embedding "
            "WHERE owner_kind = 'faculty' AND model = %s",
            (model,),
        )
    except Exception:  # noqa: BLE001
        return []


def search_faculty(
    reader: KBReader,
    topic: str,
    *,
    dept: Optional[str] = None,
    limit: int = 8,
    embedder: Optional[Callable[[list[str]], list[list[float]]]] = None,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Search anonymized faculty research profiles and department research areas. The model passes the research
    ``topic`` (keywords, may be empty) and the ``dept`` (a unit code or an exact unit name) as separate arguments.

    Returns a structured dict with ``status`` in:
      - ``"not_ingested"``: faculty tables/view missing from DB
      - ``"ok"``: matched ``faculty`` rows and/or ``top_interests`` for a department summary
      - ``"empty"``: nothing matched above threshold
    """
    q = (topic or "").strip()
    limit = max(1, min(int(limit or 8), 20))
    if not _has_tables(reader):
        return {
            "status": "not_ingested",
            "message": "Faculty research-area data is not available in this database yet.",
            "names_anonymized": True,
            "dept": None,
            "faculty": [],
            "top_interests": [],
        }

    # 1. Direct anonymized ID lookup (e.g. prof_0200 or fac_0200)
    m_prof = PROF_ID_RX.search(q)
    if m_prof:
        num = m_prof.group(1)
        rows, _ = reader.rows(
            "SELECT faculty_id, name, unit_code, also_listed, title, appointment, contact_guidance, "
            "research_evidence, research_topics, research_text, source_type, source_url, ingest_run_id, as_of_semester "
            "FROM kb.v_faculty WHERE faculty_id = %s OR lower(name) = %s LIMIT 5",
            (f"fac_{num}", f"prof_{num}"),
            cap=5,
        )
        if rows:
            return {
                "status": "ok",
                "mode": "id_lookup",
                "names_anonymized": True,
                "dept": rows[0]["unit_code"],
                "topic_query": "",
                "total_in_dept": len(rows),
                "faculty": [dict(r) for r in rows],
                "top_interests": [],
            }

    unit_code = find_department(reader, dept)
    tq = " ".join(q.lower().split())
    if not tq and not unit_code:
        # Query had no dept and only stopwords (e.g. "what research areas do professors work on?")
        top_all, _ = reader.rows(
            "SELECT label, theme, count(DISTINCT faculty_id)::int AS faculty_count "
            "FROM kb.faculty_interest WHERE invalid_at IS NULL "
            "GROUP BY label, theme ORDER BY faculty_count DESC, label LIMIT %s",
            (limit,),
            cap=limit,
        )
        themes, _ = reader.rows(
            "SELECT theme, count(DISTINCT faculty_id)::int AS faculty_count, "
            "count(DISTINCT interest_key)::int AS topic_count "
            "FROM kb.faculty_interest WHERE invalid_at IS NULL GROUP BY theme ORDER BY faculty_count DESC",
            cap=20,
        )
        return {
            "status": "ok" if (top_all or themes) else "empty",
            "mode": "overview",
            "names_anonymized": True,
            "dept": None,
            "topic_query": "",
            "themes": [dict(r) for r in themes],
            "top_interests": [dict(r) for r in top_all],
            "faculty": [],
        }

    dsql, dargs = _dept_filter_sql(unit_code)

    # 2. Department-only summary (no topic keywords)
    if unit_code and not tq:
        unit_rows, _ = reader.rows(
            "SELECT unit_code, name, grouping, research_areas FROM kb.academic_unit "
            "WHERE unit_code = %s AND invalid_at IS NULL",
            (unit_code,),
            cap=1,
        )
        cnt_rows, _ = reader.rows(
            f"SELECT count(*)::int AS n FROM kb.v_faculty f WHERE 1=1{dsql}",
            dargs,
            cap=1,
        )
        top_interests, _ = reader.rows(
            "SELECT fi.label, fi.theme, count(DISTINCT fi.faculty_id)::int AS faculty_count "
            "FROM kb.faculty_interest fi "
            f"JOIN kb.v_faculty f ON f.faculty_id = fi.faculty_id WHERE fi.invalid_at IS NULL{dsql} "
            "GROUP BY fi.label, fi.theme ORDER BY faculty_count DESC, fi.label LIMIT 12",
            dargs,
            cap=12,
        )
        sample_fac, _ = reader.rows(
            "SELECT f.faculty_id, f.name, f.unit_code, f.also_listed, f.title, f.appointment, "
            "f.contact_guidance, f.research_topics, f.research_text, f.source_type, f.source_url, "
            f"f.ingest_run_id, f.as_of_semester FROM kb.v_faculty f WHERE 1=1{dsql} "
            "ORDER BY f.faculty_id LIMIT %s",
            [*dargs, limit],
            cap=limit,
        )
        return {
            "status": "ok" if (sample_fac or top_interests) else "empty",
            "mode": "department_summary",
            "names_anonymized": True,
            "dept": unit_code,
            "dept_name": unit_rows[0]["name"] if unit_rows else unit_code,
            "unit_research_areas": unit_rows[0]["research_areas"] if unit_rows else [],
            "total_in_dept": cnt_rows[0]["n"] if cnt_rows else len(sample_fac),
            "topic_query": "",
            "top_interests": [dict(r) for r in top_interests],
            "faculty": [dict(r) for r in sample_fac],
        }

    # 3. Topic search (lexical/trigram over kb.faculty_interest + kb.v_faculty, optionally fused with embeddings)
    terms = [t for t in tq.split() if len(t) >= 2][:6]
    like_pat = f"%{tq}%"
    term_clauses = " AND ".join(["lower(f.research_text) LIKE %s"] * len(terms)) if terms else "FALSE"
    term_args = [f"%{t}%" for t in terms]
    any_term_clauses = " OR ".join(["lower(f.research_text) LIKE %s"] * len(terms)) if terms else "FALSE"

    sql = (
        "SELECT f.faculty_id, f.name, f.unit_code, f.also_listed, f.title, f.appointment, "
        "f.contact_guidance, f.research_topics, f.research_text, f.source_type, f.source_url, "
        "f.ingest_run_id, f.as_of_semester, "
        "GREATEST("
        "  CASE WHEN lower(f.research_text) LIKE %s THEN 1.0 "
        f"       WHEN ({term_clauses}) THEN 0.9 "
        f"       WHEN ({any_term_clauses}) THEN 0.6 ELSE 0.0 END, "
        "  coalesce((SELECT max(GREATEST(word_similarity(%s, lower(fi.label)), "
        "           CASE WHEN lower(fi.label) LIKE %s THEN 0.95 ELSE 0.0 END)) "
        "           FROM kb.faculty_interest fi WHERE fi.faculty_id = f.faculty_id AND fi.invalid_at IS NULL), 0.0), "
        "  word_similarity(%s, lower(f.research_text))"
        ") AS lex_score, "
        "coalesce((SELECT array_agg(DISTINCT fi.label ORDER BY fi.label) "
        "          FROM kb.faculty_interest fi WHERE fi.faculty_id = f.faculty_id AND fi.invalid_at IS NULL "
        "          AND (lower(fi.label) LIKE %s OR word_similarity(%s, lower(fi.label)) >= 0.45)), '{}') AS matched_interests "
        f"FROM kb.v_faculty f WHERE 1=1{dsql} "
        "ORDER BY lex_score DESC, f.faculty_id LIMIT 40"
    )
    params: list[Any] = [
        like_pat, *term_args, *term_args,
        tq, like_pat,
        tq,
        like_pat, tq,
        *dargs,
    ]
    rows, _ = reader.rows(sql, params, cap=40)

    scores: dict[str, float] = {}
    by_id: dict[str, dict[str, Any]] = {}
    for r in rows:
        d = dict(r)
        sc = float(d.get("lex_score") or 0.0)
        by_id[d["faculty_id"]] = d
        if sc >= 0.38:
            scores[d["faculty_id"]] = sc

    # Optional vector signal against kb.faculty_embedding when lexical matches don't already fill the cap
    if embedder is not None and model and len(scores) < limit:
        vecs = _faculty_vectors(reader, model)
        if vecs:
            try:
                import numpy as np
                from .resolve import _qvec

                qv = _qvec(embedder, tq)
                if qv is not None:
                    fids = [v["owner_id"] if "owner_id" in v else v["faculty_id"] for v in vecs]
                    mat = np.asarray([v["vector"] for v in vecs], dtype=np.float32)
                    norms = np.linalg.norm(mat, axis=1, keepdims=True)
                    norms[norms == 0] = 1.0
                    sims = (mat / norms) @ qv
                    top_idx = np.argsort(-sims)[:40]
                    vec_hits: list[tuple[str, float]] = [
                        (fids[idx], float(sims[idx]))
                        for idx in top_idx.tolist()
                        if float(sims[idx]) >= 0.40
                    ]
                    missing_ids = [fid for fid, _ in vec_hits if fid not in by_id]
                    if missing_ids:
                        extra_rows, _ = reader.rows(
                            "SELECT faculty_id, name, unit_code, also_listed, title, appointment, "
                            "contact_guidance, research_topics, research_text, source_type, source_url, "
                            "ingest_run_id, as_of_semester FROM kb.v_faculty f "
                            f"WHERE f.faculty_id = ANY(%s){dsql}",
                            [missing_ids, *dargs],
                            cap=len(missing_ids),
                        )
                        for er in extra_rows:
                            ed = dict(er)
                            ed["matched_interests"] = []
                            by_id[ed["faculty_id"]] = ed
                    for fid, sim in vec_hits:
                        if fid in by_id:
                            scores[fid] = max(scores.get(fid, 0.0), round(0.7 * scores.get(fid, 0.0) + 0.55 * sim, 4))
            except Exception:  # noqa: BLE001  embeddings optional
                pass

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    out_faculty = []
    for fid, sc in ranked:
        item = dict(by_id[fid])
        item["score"] = round(float(sc), 4)
        out_faculty.append(item)

    if not out_faculty:
        return {
            "status": "empty",
            "mode": "topic_search",
            "names_anonymized": True,
            "dept": unit_code,
            "topic_query": tq,
            "message": f"I couldn't find faculty research areas matching {tq!r}"
            + (f" in {unit_code}." if unit_code else "."),
            "faculty": [],
            "top_interests": [],
        }

    return {
        "status": "ok",
        "mode": "topic_search",
        "names_anonymized": True,
        "dept": unit_code,
        "topic_query": tq,
        "faculty": out_faculty,
        "top_interests": [],
    }
