"""Build the concept crosswalk kb.concept_link (D92, layer 1 of the table-selection plan).

    python -m backend.app.ingest.concept_links build     # make concept-links; make reset runs it after the index

Retrieval tools used to reach a table only through the one id link their author knew about. A skill with no link
to resources (sk_mass_transfer: 0 links, 29 lecture titles about it) or a roadmap topic with no owner course came
back empty although the KB had the answer. The crosswalk records, once per rebuild, every way two entities are about
the same thing, so a tool asks "what is linked to this entity, of type X" instead of knowing each table's keys.

Three sources, strongest first (a pair found by more than one keeps the strongest):
  explicit  id links already in the KB: course skill map, topic owner and teaches, resource covers, practice tags;
            plus skill -> course through a topic that teaches the skill and belongs to the course.
  name      the normalised name of a skill or topic appears whole in the name of a resource, topic, course or other
            skill (so the five skill vocabularies meet: "data structures and algorithms" in "data structures and
            algorithms fundamentals"); a placement track links to the skills it names.
  vector    cosine between stored vectors (kb.entity_embedding) >= ``vector_floor``, best ``vector_top`` per entity.
            No provider call: run ``make search-embed`` first; with no vectors this pass is skipped.

Derived: every build replaces the table in one transaction. Thresholds: ``retrieval.concept_link`` in
config/thresholds.yaml.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Optional

import psycopg
import yaml
from psycopg.rows import dict_row

from .search_index import norm

THRESHOLDS = Path(__file__).resolve().parents[3] / "config" / "thresholds.yaml"
METHOD_RANK = {"explicit": 0, "name": 1, "vector": 2}
STOP = set("a an and of the to in on for with by from at or is are introduction intro basics basic part lecture "
           "module unit chapter week i ii iii iv v".split())


def settings() -> dict[str, Any]:
    return yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["retrieval"]["concept_link"]


class Links:
    """Pairs keyed (src, dst), stored both ways; a pair keeps its strongest method, then its highest score."""

    def __init__(self, types: dict[str, str]) -> None:
        self.types = types
        self.best: dict[tuple[str, str], tuple[str, float]] = {}

    def add(self, a: str, b: str, method: str, score: float) -> None:
        if a == b or a not in self.types or b not in self.types:
            return
        score = round(max(0.0, min(1.0, float(score))), 4)
        for k in ((a, b), (b, a)):
            old = self.best.get(k)
            if old is None or (METHOD_RANK[method], -score) < (METHOD_RANK[old[0]], -old[1]):
                self.best[k] = (method, score)

    def rows(self) -> list[tuple[str, str, str, str, str, float]]:
        return [(s, d, self.types[s], self.types[d], m, sc) for (s, d), (m, sc) in sorted(self.best.items())]


def _index(c: psycopg.Connection) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """(ref -> type, member id -> group ref per family, ref -> label) from the chat index."""
    types, member, label = {}, {}, {}
    for r in c.execute("SELECT entity_ref, entity_type, label, detail FROM kb.entity_search"):
        ref, fam = r["entity_ref"], r["entity_ref"].split(":", 1)[0]
        types[ref], label[ref] = r["entity_type"], r["label"]
        member[ref] = ref
        for m in (r["detail"] or {}).get("members", []):
            member.setdefault(f"{fam}:{m['id']}", ref)
    return types, member, label


def explicit(c: psycopg.Connection, L: Links, member: dict[str, str]) -> None:
    g = lambda fam, i: member.get(f"{fam}:{i}")  # noqa: E731  (a member id -> its group's ref)
    for r in c.execute("SELECT DISTINCT course_code, skill_id FROM kb.v_course_skill"):
        if (a := g("course", r["course_code"])) and (b := g("skill", r["skill_id"])):
            L.add(a, b, "explicit", 1.0)
    for r in c.execute("SELECT topic_id, owner_kind, owner_id, teaches FROM kb.v_topic"):
        t = g("topic", r["topic_id"])
        if not t:
            continue
        owner = g(r["owner_kind"], r["owner_id"]) if r["owner_kind"] in ("course", "goal") else None
        if owner:
            L.add(t, owner, "explicit", 1.0)
        for tt in r["teaches"] or []:
            sk = g("skill", tt.get("skill_id")) if isinstance(tt, dict) else None
            if sk:
                L.add(t, sk, "explicit", 1.0)
                if owner and r["owner_kind"] == "course":  # skill -> course through the topic that teaches it
                    L.add(sk, owner, "explicit", 0.9)
    for r in c.execute("SELECT resource_id, covers FROM kb.v_resource WHERE covers IS NOT NULL"):
        res = g("resource", r["resource_id"])
        covers = r["covers"] if isinstance(r["covers"], list) else []
        for e in covers if res else []:
            if isinstance(e, dict) and e.get("topic_id"):
                tgt = g("topic", e["topic_id"])
            elif isinstance(e, str):
                tgt = g("track", e) or g("topic", e) or g("skill", e)
            else:
                tgt = None
            if tgt:
                L.add(res, tgt, "explicit", 1.0)
    for r in c.execute("SELECT item_id, topic_ids, skills_evaluated FROM kb.v_practice_item"):
        p = f"practice:{r['item_id']}"
        for i in r["topic_ids"] or []:
            if t := g("topic", i):
                L.add(p, t, "explicit", 1.0)
        for i in r["skills_evaluated"] or []:
            if s := g("skill", i) or g("topic", i):
                L.add(p, s, "explicit", 1.0)


def _content(text: str) -> str:
    """Normalised content words: stop words dropped, so "Data Structures & Algorithms" meets "data structures and
    algorithms fundamentals" (the ampersand and the "and" both vanish)."""
    return " ".join(w for w in norm(text).split() if w not in STOP)


def _phrase(text: str, min_chars: int) -> Optional[str]:
    """A name usable for whole-phrase matching: content words only, long enough to be specific."""
    n = _content(text)
    return n if n and len(n) >= min_chars else None


def _grams(text: str, longest: int) -> Iterable[str]:
    w = _content(text).split()
    for i in range(len(w)):
        for j in range(i + 1, min(len(w), i + longest) + 1):
            yield " ".join(w[i:j])


def by_name(c: psycopg.Connection, L: Links, types: dict[str, str], label: dict[str, str], cfg: dict[str, Any]) -> None:
    """A skill's or topic's name found whole inside a resource's, topic's or course's name. Found through the n-grams
    of each target name, so the cost is linear in the KB, not one comparison per pair."""
    min_chars, cap, longest = cfg["name_min_chars"], cfg["name_cap"], cfg["name_max_words"]
    phrases: dict[str, list[str]] = defaultdict(list)
    for ref, t in types.items():
        if t in ("skill", "topic") and (p := _phrase(label[ref], min_chars)) and len(p.split()) <= longest:
            phrases[p].append(ref)
    for r in c.execute("SELECT track_id, skills FROM kb.v_role_track"):  # a track's named skills
        ref = f"track:{r['track_id']}"
        for s in r["skills"] or []:
            nm = (s.get("label") or s.get("tag") or "") if isinstance(s, dict) else str(s)
            for sk in phrases.get(_content(nm), []):
                L.add(ref, sk, "name", 0.9)
    hits: dict[str, list[str]] = defaultdict(list)
    for ref, t in types.items():
        if t not in ("resource", "topic", "course", "skill"):  # skill: "data structures" in "data structures and ..."
            continue
        name = label[ref].split(" ", 1)[1] if t == "course" and " " in label[ref] else label[ref]
        for gram in set(_grams(name, longest)):
            for src in phrases.get(gram, []):
                if src != ref:
                    hits[src].append(ref)
    for src, dsts in hits.items():
        # a common name ("design") matches thousands of titles: keep the closest (shortest) names only
        for dst in sorted(set(dsts), key=lambda d: (len(label[d]), d))[:cap]:
            L.add(src, dst, "name", 0.8)


def by_vector(c: psycopg.Connection, L: Links, cfg: dict[str, Any]) -> int:
    """Cosine links from stored vectors; returns how many sources had a vector (0: pass skipped)."""
    import numpy as np

    row = c.execute("SELECT model, count(*) AS n FROM kb.entity_embedding GROUP BY model ORDER BY n DESC LIMIT 1"
                    ).fetchone()
    if not row:
        return 0
    refs, kinds, vecs = [], [], []
    for r in c.execute("SELECT e.entity_ref, s.entity_type, e.vector FROM kb.entity_embedding e JOIN kb.entity_search "
                       "s ON s.entity_ref = e.entity_ref WHERE e.model = %s ORDER BY e.entity_ref", (row["model"],)):
        refs.append(r["entity_ref"])
        kinds.append(r["entity_type"])
        vecs.append(r["vector"])
    if not refs:
        return 0
    m = np.asarray(vecs, dtype=np.float32)
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1.0
    m /= n
    kinds_a = np.asarray(kinds)
    floor, top = float(cfg["vector_floor"]), int(cfg["vector_top"])
    pairs = {"skill": ("resource", "topic", "course"), "topic": ("resource", "course"), "role_track": ("skill",)}
    srcs = 0
    for st, dts in pairs.items():
        si = np.nonzero(kinds_a == st)[0]
        di = np.nonzero(np.isin(kinds_a, list(dts)))[0]
        if not len(si) or not len(di):
            continue
        srcs += len(si)
        D = m[di]
        for start in range(0, len(si), 512):
            block = si[start:start + 512]
            S = m[block] @ D.T
            k = min(top, S.shape[1])
            best = np.argpartition(-S, k - 1, axis=1)[:, :k]
            for row_i, cols in enumerate(best):
                for col in cols:
                    sc = float(S[row_i, col])
                    if sc >= floor:
                        L.add(refs[block[row_i]], refs[di[col]], "vector", sc)
    return srcs


def build(conninfo: str) -> dict[str, Any]:
    """Replace kb.concept_link in one transaction. Returns counts per method and the entities left unlinked."""
    cfg = settings()
    with psycopg.connect(conninfo, row_factory=dict_row) as c:
        types, member, label = _index(c)
        for r in c.execute("SELECT item_id, title FROM kb.v_practice_item"):
            types[f"practice:{r['item_id']}"], label[f"practice:{r['item_id']}"] = "practice", r["title"] or ""
        L = Links(types)
        explicit(c, L, member)
        by_name(c, L, types, label, cfg)
        vec_sources = by_vector(c, L, cfg)
        rows = L.rows()
        with c.transaction():
            c.execute("DELETE FROM kb.concept_link")
            with c.cursor() as cur:
                cur.executemany("INSERT INTO kb.concept_link (src_ref, dst_ref, src_type, dst_type, method, score) "
                                "VALUES (%s, %s, %s, %s, %s, %s)", rows)
    by_method: dict[str, int] = defaultdict(int)
    linked = set()
    for s, _, _, _, m, _ in rows:
        by_method[m] += 1
        linked.add(s)
    # data-quality signal: skills and topics nothing links to are the ones a lookup can only reach by their own table
    unlinked = {t: sum(1 for r, ty in types.items() if ty == t and r not in linked) for t in ("skill", "topic")}
    return {"links": len(rows), "by_method": dict(by_method), "vector_sources": vec_sources, "unlinked": unlinked}


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.ingest.concept_links")
    ap.add_argument("cmd", choices=["build"])
    ap.parse_args(argv)
    print(json.dumps(build(database_url()), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
