"""Link NPTEL lectures to engine-KB topics (decision D30), so the recommender can schedule real lectures.

    python -m backend.app.ingest.nptel_topics build      (make nptel-topics)

Reads only vectors that are already stored: lecture vectors from ``kb.nptel_embedding`` and topic vectors from
``kb.entity_embedding`` (the chat index, which covers the engine topics in ``kb.topic`` and the workbook topics;
identical titles share one entry whose ``detail.members`` lists every topic id). Both must come from the same
model. No network call: run it after ``make search-embed`` and the NPTEL embedding pass. Topics or lectures without
a vector are skipped and counted.

For every topic it keeps the ``build_top`` best video lectures scoring at least ``build_floor`` (cosine). The reader
(recommendation_system/src/kb_sources.py) applies the stricter ``min_score`` and ``per_topic``, so those can be tuned
without a rebuild. The write is a diff: a rerun on unchanged vectors changes nothing.

Second pass (D32): for the pre-approved courses (``kb.nptel_approved_course``) it writes ``kb.nptel_course_topic``,
the topics a whole course covers: at least ``build_min_lectures`` of its lectures score ``build_lecture_floor`` or
more against the topic, or the course's own vector scores ``build_course_floor`` or more and the topic is among its
``build_course_top`` best. Those courses become credit-eligible open courses in the recommender.
"""
from __future__ import annotations

import argparse
from typing import Any, Optional

import numpy as np
import psycopg
from psycopg.rows import dict_row

from recommendation_system.src.kb_sources import settings

SCORE_DIGITS = 4  # scores are stored rounded, so float noise between runs is not a change


def _unit(rows: list[list[float]]) -> np.ndarray:
    a = np.asarray(rows, dtype=np.float32)
    n = np.linalg.norm(a, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return a / n


def _topics(c: psycopg.Connection, model: str) -> tuple[list[str], list[list[float]], int]:
    """(topic ids, vectors, topics with no vector) for the current engine and workbook topics."""
    live = {r["id"] for r in c.execute("SELECT id FROM kb.topic WHERE invalid_at IS NULL "
                                       "UNION SELECT id FROM kb.workbook_topic WHERE invalid_at IS NULL")}
    ids, vecs, seen = [], [], set()
    for r in c.execute("SELECT s.detail, e.vector FROM kb.entity_search s JOIN kb.entity_embedding e "
                       "ON e.entity_ref = s.entity_ref AND e.model = %s WHERE s.entity_type = 'topic' "
                       "ORDER BY s.entity_ref", (model,)):
        for m in (r["detail"] or {}).get("members", []):
            if m["id"] in live and m["id"] not in seen:
                seen.add(m["id"])
                ids.append(m["id"])
                vecs.append(r["vector"])
    return ids, vecs, len(live - seen)


def _lectures(c: psycopg.Connection, model: str) -> tuple[list[tuple[str, int]], list[list[float]]]:
    keys, vecs = [], []
    for r in c.execute("SELECT l.course_id, l.lecture_number, e.vector FROM kb.nptel_lecture l "
                       "JOIN kb.nptel_course n ON n.course_id = l.course_id AND n.invalid_at IS NULL "
                       "JOIN kb.nptel_embedding e ON e.owner_kind = 'lecture' AND e.model = %s "
                       "     AND e.owner_id = l.course_id || '#' || l.lecture_number "
                       "WHERE l.invalid_at IS NULL AND l.link_kind = 'video' "
                       "ORDER BY l.course_id, l.lecture_number", (model,)):
        keys.append((r["course_id"], r["lecture_number"]))
        vecs.append(r["vector"])
    return keys, vecs


def link(topic_ids: list[str], topic_vecs: Any, lecture_keys: list[tuple[str, int]], lecture_vecs: Any, *,
         floor: float, top: int, chunk: int = 256) -> list[tuple[str, int, str, float, int]]:
    """(course_id, lecture_number, topic_id, score, rank) for each topic's best lectures. Pure: tested directly."""
    if not topic_ids or not lecture_keys:
        return []
    T, L = _unit(topic_vecs), _unit(lecture_vecs)
    out = []
    for start in range(0, len(topic_ids), chunk):
        S = T[start:start + chunk] @ L.T
        k = min(top, S.shape[1])
        best = np.argpartition(-S, k - 1, axis=1)[:, :k]
        for i, cols in enumerate(best):
            scored = sorted(((round(float(S[i, j]), SCORE_DIGITS), lecture_keys[j]) for j in cols),
                            key=lambda x: (-x[0], x[1]))
            rank = 0
            for score, (cid, n) in scored:
                if score < floor:
                    break
                rank += 1
                out.append((cid, n, topic_ids[start + i], score, rank))
    return out


def course_topics(topic_ids: list[str], topic_vecs: Any, lectures: dict[str, list[Any]],
                  courses: dict[str, Any], cfg: dict[str, Any]) -> list[tuple[str, str, int, float, float, str]]:
    """(course_id, topic_id, lectures, best lecture score, course score, method) for each approved course. Pure."""
    if not topic_ids:
        return []
    T = _unit(topic_vecs)
    out = []
    for cid in sorted(set(lectures) | set(courses)):
        lec = T @ _unit(lectures[cid]).T if lectures.get(cid) else None    # topics x lectures
        n = (lec >= cfg["build_lecture_floor"]).sum(axis=1) if lec is not None else None
        best = lec.max(axis=1) if lec is not None else None
        cs = (T @ _unit([courses[cid]])[0]) if cid in courses else None
        top = set(np.argsort(-cs)[:cfg["build_course_top"]]) if cs is not None else set()
        for j, tid in enumerate(topic_ids):
            by_lec = n is not None and n[j] >= cfg["build_min_lectures"]
            by_course = cs is not None and j in top and cs[j] >= cfg["build_course_floor"]
            if by_lec or by_course:
                out.append((cid, tid, int(n[j]) if n is not None else 0,
                            round(float(best[j]), SCORE_DIGITS) if best is not None else 0.0,
                            round(float(cs[j]), SCORE_DIGITS) if cs is not None else 0.0,
                            "both" if by_lec and by_course else ("lectures" if by_lec else "course")))
    return out


def _approved(c: psycopg.Connection, model: str) -> tuple[dict[str, list[Any]], dict[str, Any]]:
    lectures: dict[str, list[Any]] = {}
    for r in c.execute("SELECT l.course_id, e.vector FROM kb.nptel_lecture l "
                       "JOIN kb.nptel_embedding e ON e.owner_kind = 'lecture' AND e.model = %s "
                       "     AND e.owner_id = l.course_id || '#' || l.lecture_number "
                       "WHERE l.invalid_at IS NULL AND l.course_id IN (SELECT course_id FROM kb.nptel_approved_course "
                       "     WHERE invalid_at IS NULL) ORDER BY l.course_id, l.lecture_number", (model,)):
        lectures.setdefault(r["course_id"], []).append(r["vector"])
    courses = {r["owner_id"]: r["vector"] for r in c.execute(
        "SELECT owner_id, vector FROM kb.nptel_embedding WHERE owner_kind = 'course' AND model = %s AND owner_id IN "
        "(SELECT course_id FROM kb.nptel_approved_course WHERE invalid_at IS NULL)", (model,))}
    return lectures, courses


def _write_course_topics(c: psycopg.Connection, rows: list[tuple], model: str) -> dict[str, int]:
    new = {(r[0], r[1]): r[2:] for r in rows}
    counts = {"inserted": 0, "updated": 0, "deleted": 0, "unchanged": 0}
    with c.transaction():
        old = {(r["course_id"], r["topic_id"]): (r["lectures"], round(r["best_score"], SCORE_DIGITS),
                                                 round(r["course_score"], SCORE_DIGITS), r["method"], r["model"])
               for r in c.execute("SELECT * FROM kb.nptel_course_topic")}
        for k, v in new.items():
            if k not in old:
                c.execute("INSERT INTO kb.nptel_course_topic (course_id, topic_id, lectures, best_score, course_score, "
                          "method, model) VALUES (%s, %s, %s, %s, %s, %s, %s)", (*k, *v, model))
                counts["inserted"] += 1
            elif old[k] != (*v, model):
                c.execute("UPDATE kb.nptel_course_topic SET lectures = %s, best_score = %s, course_score = %s, "
                          "method = %s, model = %s, built_at = now() WHERE course_id = %s AND topic_id = %s",
                          (*v, model, *k))
                counts["updated"] += 1
            else:
                counts["unchanged"] += 1
        for k in old.keys() - new.keys():
            c.execute("DELETE FROM kb.nptel_course_topic WHERE course_id = %s AND topic_id = %s", k)
            counts["deleted"] += 1
    return counts


def build(conninfo: str, model: Optional[str] = None) -> dict[str, Any]:
    cfg = settings()["nptel_lectures"]
    with psycopg.connect(conninfo, autocommit=True, row_factory=dict_row) as c:
        if model is None:
            r = c.execute("SELECT model, count(*) n FROM kb.nptel_embedding WHERE owner_kind = 'lecture' "
                          "GROUP BY model ORDER BY n DESC LIMIT 1").fetchone()
            if r is None:
                return {"status": "skipped", "reason": "no NPTEL lecture vectors (run the NPTEL embedding pass)"}
            model = r["model"]
        tids, tvecs, no_vec = _topics(c, model)
        keys, lvecs = _lectures(c, model)
        if not tids or not keys:
            return {"status": "skipped", "model": model, "topics": len(tids), "lectures": len(keys),
                    "topics_without_vector": no_vec,
                    "reason": "no topic vectors (run make search-embed)" if not tids else "no lecture vectors"}
        rows = link(tids, tvecs, keys, lvecs, floor=float(cfg["build_floor"]), top=int(cfg["build_top"]))
        new = {(a, b, t): (s, r) for a, b, t, s, r in rows}
        counts = {"inserted": 0, "updated": 0, "deleted": 0, "unchanged": 0}
        with c.transaction():
            old = {(r["course_id"], r["lecture_number"], r["topic_id"]): (r["score"], r["rank"], r["model"])
                   for r in c.execute("SELECT * FROM kb.nptel_topic_link")}
            for k, (s, r) in new.items():
                o = old.get(k)
                if o is None:
                    c.execute("INSERT INTO kb.nptel_topic_link (course_id, lecture_number, topic_id, score, rank, "
                              "model) VALUES (%s, %s, %s, %s, %s, %s)", (*k, s, r, model))
                    counts["inserted"] += 1
                elif (round(o[0], SCORE_DIGITS), o[1], o[2]) != (s, r, model):
                    c.execute("UPDATE kb.nptel_topic_link SET score = %s, rank = %s, model = %s, built_at = now() "
                              "WHERE course_id = %s AND lecture_number = %s AND topic_id = %s", (s, r, model, *k))
                    counts["updated"] += 1
                else:
                    counts["unchanged"] += 1
            for k in old.keys() - new.keys():  # derived rows: a stale link is removed, the sources keep history
                c.execute("DELETE FROM kb.nptel_topic_link WHERE course_id = %s AND lecture_number = %s AND "
                          "topic_id = %s", k)
                counts["deleted"] += 1
        out = {"status": "built", "model": model, "topics": len(tids), "lectures": len(keys),
               "topics_without_vector": no_vec, "links": len(new), "topics_linked": len({k[2] for k in new}),
               **counts}
        if c.execute("SELECT to_regclass('kb.nptel_course_topic') AS t").fetchone()["t"] is not None:
            acfg = settings()["nptel_approved_courses"]
            lec, crs = _approved(c, model)
            ct = course_topics(tids, tvecs, lec, crs, acfg)
            out["approved_courses"] = {"courses": len(set(lec) | set(crs)), "links": len(ct),
                                       "courses_linked": len({r[0] for r in ct}),
                                       **_write_course_topics(c, ct, model)}
        return out


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.ingest.nptel_topics")
    ap.add_argument("cmd", choices=["build"])
    ap.parse_args(argv)
    print(build(database_url()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
