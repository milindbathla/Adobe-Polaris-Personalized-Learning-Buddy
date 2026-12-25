"""Which engine skills an NPTEL lecture teaches: kb.nptel_lecture_skill (migration 0022, decision D51).

    python -m teachback.skills --lecture 103102211:2            # show one lecture's mapping (writes nothing)
    python -m teachback.skills --sample 40                      # coverage by step on a deterministic sample
    python -m teachback.skills --lecture 103102211:2 --write    # store it (rubric builds store it too)

Skills are the ones the assessment engine tests and the recommender plans with (sk_* / nc_* / cs_*, D33), so a
teach-back result can update mastery with no translation table. Three steps propose candidates:

  topic_link   kb.nptel_topic_link links the lecture to topics; a topic's skills come from kb.topic.teaches (engine
               topics) or kb.topic_skill_mapping (workbook topics: the nc_* skill and its sk_* course_links).
  skill_group  the course's extra.skills_acquired groups lectures under one NPTEL skill; a lecture with no usable
               topic link inherits the strong topic links of the other lectures in its groups.
  embedding    the lecture's stored vector (kb.nptel_embedding) against the skills' stored vectors
               (kb.entity_embedding), when neither step above gave anything.

Every candidate passes one gate, whatever step found it: it must be a known skill of the allowed lists, not on the
deny list, and close to the lecture itself (its cosine within ``max_gap`` of the lecture's best skill cosine). A
candidate with no stored vector cannot be checked, so only a strong link carries it. Thresholds are in
config/thresholds.yaml (``teachback.skill_map``). No model is called: every vector is already stored.

When nothing passes, the lecture keeps its NPTEL skill labels as ``nptel:<slug>`` rows (``nptel_label``). A session
on it still runs and grades, but no mastery update is pushed for an unmapped skill. An admin's rows for a lecture
(``origin = 'admin'``) replace the computed mapping and are never overwritten by a rebuild.
"""
import argparse
import os
import sys
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np
import yaml

from app.config import ROOT

from . import source

THRESHOLDS = Path(os.environ.get("TEACHBACK_THRESHOLDS", str(ROOT.parent / "config" / "thresholds.yaml")))


@lru_cache(maxsize=1)
def settings_root() -> dict:
    """``teachback`` from config/thresholds.yaml."""
    return yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["teachback"]


def settings() -> dict:
    return settings_root()["skill_map"]


@lru_cache(maxsize=1)
def catalogue() -> dict:
    """The skills a lecture may map to: {id: name}, and the unit vectors of those that have one."""
    cfg = settings()
    names = {r["skill_id"]: r["name"] for r in source._rows(
        "SELECT skill_id, name FROM kb.v_skill WHERE skill_list = ANY(%s)", (cfg["skill_lists"],))}
    for d in cfg.get("deny_skills") or []:
        names.pop(d, None)
    rows = source._rows("SELECT substr(entity_ref, 7) AS id, vector FROM kb.entity_embedding WHERE entity_ref "
                        "LIKE 'skill:%%' AND model = %s ORDER BY entity_ref", (cfg["embedding_model"],))
    rows = [r for r in rows if r["id"] in names]
    ids = [r["id"] for r in rows]
    m = np.array([r["vector"] for r in rows], dtype=np.float32) if rows else np.zeros((0, 1), dtype=np.float32)
    if len(m):
        m /= np.linalg.norm(m, axis=1, keepdims=True)
    return {"names": names, "ids": ids, "index": {k: i for i, k in enumerate(ids)}, "matrix": m}


def _lecture_vector(course_id: str, lecture_number: int):
    rows = source._rows("SELECT vector FROM kb.nptel_embedding WHERE owner_kind = 'lecture' AND owner_id = %s "
                        "AND model = %s", (f"{course_id}#{lecture_number}", settings()["embedding_model"]))
    if not rows:
        return None
    v = np.array(rows[0]["vector"], dtype=np.float32)
    return v / (np.linalg.norm(v) or 1.0)


def _linked_skills(course_id: str, lectures: list[int], min_link: float) -> list[dict]:
    """Skills reached through kb.nptel_topic_link for these lectures of one course, with the link's score."""
    if not lectures:
        return []
    return source._rows(
        "SELECT l.lecture_number, l.topic_id, l.score, s.skill_id, coalesce(s.weight, 1.0) AS weight "
        "  FROM kb.nptel_topic_link l "
        "  JOIN LATERAL ("
        "       SELECT t ->> 'skill_id' AS skill_id, (t ->> 'weight')::float8 AS weight "
        "         FROM kb.topic tp, jsonb_array_elements(tp.teaches) t "
        "        WHERE tp.id = l.topic_id AND tp.invalid_at IS NULL "
        "       UNION ALL SELECT m.noncourse_skill_id, 1.0 FROM kb.topic_skill_mapping m "
        "        WHERE m.topic_id = l.topic_id AND m.invalid_at IS NULL AND m.noncourse_skill_id <> '' "
        "       UNION ALL SELECT cl ->> 'skill_id', (cl ->> 'weight')::float8 "
        "         FROM kb.topic_skill_mapping m, jsonb_array_elements(m.course_links) cl "
        "        WHERE m.topic_id = l.topic_id AND m.invalid_at IS NULL) s ON s.skill_id IS NOT NULL "
        " WHERE l.course_id = %s AND l.lecture_number = ANY(%s) AND l.score >= %s",
        (str(course_id), [int(n) for n in lectures], float(min_link)))


def _group_lectures(course_id: str, lecture_number: int) -> list[int]:
    """The other lectures that share one of this lecture's skills_acquired groups."""
    rows = source._rows("SELECT extra FROM kb.nptel_course WHERE course_id = %s AND invalid_at IS NULL",
                        (str(course_id),))
    out = set()
    for s in ((rows[0]["extra"] or {}).get("skills_acquired") or []) if rows else []:
        nums = source._lectures_of(s) if isinstance(s, dict) else set()
        if lecture_number in nums:
            out |= nums
    out.discard(lecture_number)
    return sorted(out)


def map_lecture(course_id: str, lecture_number: int) -> dict:
    """{"skills": [{skill_id, label, weight, mapping_source, score, topic_id}], "report": {...}}. Writes nothing."""
    cfg, cat = settings(), catalogue()
    vec = _lecture_vector(course_id, lecture_number)
    cos = (cat["matrix"] @ vec) if vec is not None and len(cat["matrix"]) else None
    best = float(cos.max()) if cos is not None else None
    report = {"lecture_vector": vec is not None, "best_cosine": round(best, 4) if best is not None else None,
              "rejected": []}

    def cosine(skill_id):
        i = cat["index"].get(skill_id)
        return float(cos[i]) if cos is not None and i is not None else None

    def gate(skill_id, link, unchecked_min):
        """None when the candidate passes, else why it does not."""
        if skill_id not in cat["names"]:
            return "not an allowed skill"
        c = cosine(skill_id)
        if c is None:
            return None if link is not None and link >= unchecked_min else "no vector to check it and the link is weak"
        return None if c >= best - cfg["max_gap"] else f"cosine {c:.3f} is too far below the lecture's best {best:.3f}"

    found: dict[str, dict] = {}

    def take(rows, source_name, unchecked_min):
        for r in rows:
            why = gate(r["skill_id"], float(r["score"]), unchecked_min)
            if why:
                report["rejected"].append({"skill_id": r["skill_id"], "via": source_name, "reason": why})
                continue
            evidence = float(r["score"]) * float(r["weight"] or 1.0)
            if evidence > found.get(r["skill_id"], {}).get("evidence", -1):
                found[r["skill_id"]] = {"skill_id": r["skill_id"], "mapping_source": source_name,
                                        "score": round(float(r["score"]), 4), "topic_id": r["topic_id"],
                                        "evidence": evidence}

    tl = cfg["topic_link"]
    take(_linked_skills(course_id, [lecture_number], tl["min_link"]), "topic_link", tl["min_link_unchecked"])
    if not found:
        sg = cfg["skill_group"]
        take(_linked_skills(course_id, _group_lectures(course_id, lecture_number), sg["min_link"]), "skill_group",
             sg["min_link"])
    if not found and cos is not None:
        em = cfg["embedding"]
        for i in np.argsort(-cos)[: em["max_skills"]]:
            if float(cos[i]) >= em["min_cosine"] and float(cos[i]) >= best - em["second_within"]:
                k = cat["ids"][int(i)]
                found[k] = {"skill_id": k, "mapping_source": "embedding", "score": round(float(cos[i]), 4),
                            "topic_id": None, "evidence": float(cos[i])}
    chosen = sorted(found.values(), key=lambda x: (-x["evidence"], x["skill_id"]))[: cfg["max_skills"]]
    total = sum(x["evidence"] for x in chosen)
    skills = [{"skill_id": x["skill_id"], "label": cat["names"][x["skill_id"]],
               "weight": round(x["evidence"] / total, 4), "mapping_source": x["mapping_source"],
               "score": x["score"], "topic_id": x["topic_id"]} for x in chosen]
    if not skills:  # nothing passed: keep the lecture's NPTEL labels, never pushed to mastery
        labels = source.lecture(course_id, lecture_number)["skills"]
        skills = [{"skill_id": "nptel:" + source.slug(s["label"]), "label": s["label"],
                   "weight": round(1 / len(labels), 4), "mapping_source": "nptel_label", "score": None,
                   "topic_id": None} for s in labels]
    report["rejected"] = report["rejected"][:10]
    return {"skills": skills, "report": report}


def pushable(skills: list[dict]) -> list[dict]:
    """The skills a mastery update may go to: mapped ones only."""
    return [s for s in skills if s["mapping_source"] != "nptel_label"]


def _sample(n: int) -> list[tuple[str, int]]:
    rows = source._rows("SELECT course_id, lecture_number FROM kb.nptel_lecture WHERE invalid_at IS NULL "
                        "AND summary_quality = 'ok' ORDER BY md5(course_id || '#' || lecture_number) LIMIT %s", (n,))
    return [(str(r["course_id"]), int(r["lecture_number"])) for r in rows]


def _fmt(s: dict) -> str:
    score = "" if s["score"] is None else f" {s['score']:.3f}"
    return f"{s['skill_id']} ({s['label'][:40]}) w={s['weight']} via {s['mapping_source']}{score}"


def main(argv=None) -> int:
    from . import db
    ap = argparse.ArgumentParser(prog="teachback.skills")
    ap.add_argument("--lecture", action="append", default=[], help="COURSE_ID:LECTURE_NUMBER (repeatable)")
    ap.add_argument("--sample", type=int, default=0, help="map a deterministic sample of N lectures")
    ap.add_argument("--write", action="store_true", help="store the mapping in kb.nptel_lecture_skill")
    a = ap.parse_args(argv)
    todo = [(s.partition(":")[0], int(s.partition(":")[2])) for s in a.lecture] + (_sample(a.sample) if a.sample else [])
    by_source = defaultdict(int)
    for cid, n in todo:
        m = map_lecture(cid, n)
        kinds = sorted({s["mapping_source"] for s in m["skills"]}) or ["none"]
        for k in kinds:
            by_source[k] += 1
        print(f"{cid}:{n}  " + ("; ".join(_fmt(s) for s in m["skills"]) or "(no skills)"))
        if a.write:
            db.save_lecture_skills(cid, n, m["skills"])
    if len(todo) > 1:
        print("lectures by mapping step:", dict(sorted(by_source.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
