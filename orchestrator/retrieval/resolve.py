"""resolve_entity: which KB entity does the student's text mean? (design doc 4.2, build plan R1)

Cheapest first: exact code / alias / nickname, then trigram word similarity, then embeddings (only when vectors
exist for the current model). It never supplies facts, only the entity ref. Decisions use the thresholds in
config/thresholds.yaml; a close race is AMBIGUOUS so the buddy asks instead of guessing.
"""
from __future__ import annotations

import re
import threading
from typing import Any, Callable, Iterable, Optional, Sequence

from . import config
from .db import KBReader
from .models import Candidate, Resolution

Embedder = Callable[[list[str]], list[list[float]]]
CODE = re.compile(r"^[A-Z]{2,5}\s?\d{3}[A-Z]?$")
CODE_IN = re.compile(r"\b[A-Z]{2,5}\s?\d{3}[A-Z]?\b")

def norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def _types_sql(types: Optional[Sequence[str]]) -> tuple[str, list[Any]]:
    return (" AND entity_type = ANY(%s)", [list(types)]) if types else ("", [])


def _near_student(c: Candidate, prefer: set[str], dept: Optional[str]) -> bool:
    """The candidate is in the student's context, is a course of their department, or is a topic owned by one."""
    if c.entity_ref in prefer:
        return True
    d = (dept or "").upper()
    if c.entity_type == "course":
        return bool(d) and (c.detail.get("dept") or "").upper() == d
    owners = [m.get("owner") for m in c.detail.get("members", []) if m.get("owner_kind") == "course" and m.get("owner")]
    return any(f"course:{o}" in prefer or (d and str(o).upper().startswith(d)) for o in owners)


def _decide(text: str, cands: list[Candidate], floor: float, type_priority: Sequence[str],
            prefer: set[str], prefer_dept: Optional[str], method: str) -> Optional[Resolution]:
    """None when nothing clears ``floor`` (the caller tries the next step).

    A near tie is settled, in order, by: the one candidate of the type the plan wants most; the one candidate the
    student already has in context (plan, record, goal); the one course of the student's department. Otherwise it
    stays AMBIGUOUS and the buddy asks."""
    margin, k = config.get("resolve.margin"), config.get("resolve.max_candidates")
    cands = [c for c in cands if c.score >= floor]
    if not cands:
        return None
    rank = {t: i for i, t in enumerate(type_priority)}
    cands.sort(key=lambda c: (-c.score, c.entity_ref not in prefer, rank.get(c.entity_type, 99), c.entity_ref))
    top = cands[0]
    close = [c for c in cands if top.score - c.score < margin]
    if len(close) > 1:
        # within one type, an entry whose own name is the words asked beats one matched through an alias or a longer
        # label: "machine learning" tied the skill "Machine learning" with the skill "Machine learning fundamentals
        # and evaluation" (alias) and the answer was nothing at all (D117). Ties across types are left to the rules
        # below ("process safety": the course CHE412 or the skill is still asked)
        named_types = {c.entity_type for c in close if norm(c.label) == norm(text)}
        close = [c for c in close if c.entity_type not in named_types or norm(c.label) == norm(text)]
    if len(close) > 1 and len({c.entity_type for c in close}) > 1 and (prefer or prefer_dept):
        # Layer 3 (D92): a tie across types goes to the one candidate tied to the student's world before the plan's
        # type order. "conduction" tied ME641 (another department's catalogue course) with t_conduction (a topic of
        # CHE212); course-first type order picked ME641 for a chemical engineering student.
        mine = [c for c in close if _near_student(c, prefer, prefer_dept)]
        if len(mine) == 1:
            close = mine
    if len(close) > 1 and type_priority:
        best = min(rank.get(c.entity_type, 99) for c in close)
        of_best = [c for c in close if rank.get(c.entity_type, 99) == best]
        if best < 99 and len(of_best) == 1:
            close = of_best
    if len(close) > 1 and prefer:
        known = [c for c in close if c.entity_ref in prefer]
        if len(known) == 1:
            close = known
    if len(close) > 1 and (prefer or prefer_dept):
        # same type: the one course of the student's department, or the one topic its courses own. "Explain
        # entropy" asked a four-way question; for a CHE student CHE603M's "Entropy accounting" is the one (review 2 Q7)
        own = [c for c in close if _near_student(c, prefer, prefer_dept)]
        if len(own) == 1:
            close = own
    if len(close) == 1:
        return Resolution(text=text, decision="RESOLVED", candidates=[close[0]] + [c for c in cands if c is not close[0]][:k - 1],
                          method=method)  # type: ignore[arg-type]
    return Resolution(text=text, decision="AMBIGUOUS", candidates=close[:k], method=method)  # type: ignore[arg-type]


class _VectorCache:
    """Entity vectors per (url, model), loaded once and reloaded when the count changes (a rebuild or embed run)."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, str], tuple[int, Any]] = {}
        self._lock = threading.Lock()

    def get(self, reader: KBReader, model: str) -> Optional[tuple[list[str], Any, Any]]:
        """(refs, entity types, unit float32 matrix). numpy, and typed, since the index gained ~18k NPTEL resource
        vectors (D84): a pure-Python scan of 25k x 768 took seconds, and an untyped top 40 filtered by type afterwards
        could leave a course lookup with no candidate at all."""
        import numpy as np
        n = reader.rows("SELECT count(*) AS n FROM kb.entity_embedding WHERE model = %s", (model,))[0][0]["n"]
        key = (reader.url, model)
        with self._lock:
            hit = self._data.get(key)
            if hit and hit[0] == n:
                return hit[1]
        rows = reader.bulk("SELECT e.entity_ref, s.entity_type, e.vector FROM kb.entity_embedding e "
                           "JOIN kb.entity_search s USING (entity_ref) WHERE e.model = %s", (model,))
        if not rows:
            return None
        m = np.asarray([r["vector"] for r in rows], dtype=np.float32)
        norms = np.linalg.norm(m, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        data = ([r["entity_ref"] for r in rows], np.asarray([r["entity_type"] for r in rows]), m / norms)
        with self._lock:
            self._data[key] = (n, data)
        return data


VECTORS = _VectorCache()


def _qvec(embedder: Embedder, text: str) -> Any:
    import numpy as np
    from . import hybrid
    h = hybrid.current()
    if h is not None and h.embedder is not None:  # the per-process cache: one provider call per distinct mention
        v = h.qvec(text)
        if v is not None:
            return v
    try:
        raw = embedder([text])[0]
    except Exception:  # noqa: BLE001  provider down: no embedding step this turn
        return None
    a = np.asarray(raw, dtype=np.float32)
    n = float(np.linalg.norm(a))
    return a / n if n else None


def _settle_by_meaning(reader: KBReader, text: str, res: Resolution, embedder: Embedder, model: str
                       ) -> Optional[Resolution]:
    """Hybrid tie-break (D84): fuzzy left a near tie ("data" -> several "data ..." entries). When one tied candidate
    is clearly closer in meaning (by ``hybrid.tie_margin`` cosine) it is RESOLVED; otherwise it stays AMBIGUOUS."""
    from . import hybrid
    if hybrid.too_short(text):
        return None
    data = VECTORS.get(reader, model)
    if not data or len(res.candidates) < 2:
        return None
    qv = _qvec(embedder, text)
    if qv is None:
        return None
    refs_all, _, m = data
    pos = {r: i for i, r in enumerate(refs_all)}
    cos = {c.entity_ref: float(m[pos[c.entity_ref]] @ qv) for c in res.candidates if c.entity_ref in pos}
    if len(cos) < 2:
        return None
    top = sorted(cos.items(), key=lambda x: -x[1])
    if top[0][1] < float(hybrid.cfg("entity_min")) or top[0][1] - top[1][1] < float(hybrid.cfg("tie_margin")):
        return None
    win = next(c for c in res.candidates if c.entity_ref == top[0][0])
    return Resolution(text=text, decision="RESOLVED", candidates=[win] + [c for c in res.candidates if c is not win],
                      method="fuzzy")


def _goal_overlay(reader: KBReader, q: str, floor: float, allowed_types: Optional[Sequence[str]]) -> list[Candidate]:
    """Goals in kb.v_goal that the entity index (kb.entity_search) lacks (12 on the shared data, e.g. competitive:01
    UPSC Civil Services, so "the UPSC Civil Services goal" resolved to the career; K08). Read straight from the goal
    view, exact name first, then by word similarity; never merged-away goals."""
    if allowed_types and "goal" not in allowed_types:
        return []
    try:
        rows, _ = reader.rows(
            "SELECT 'goal:' || g.goal_id AS entity_ref, g.name AS label, "
            "CASE WHEN lower(g.name) = %s THEN 1.0 ELSE 0.6 * word_similarity(%s, lower(g.name)) "
            "+ 0.4 * similarity(%s, lower(g.name)) END AS score FROM kb.v_goal g "
            "WHERE g.merged_into IS NULL AND NOT EXISTS (SELECT 1 FROM kb.entity_search e "
            "WHERE e.entity_ref = 'goal:' || g.goal_id) AND (lower(g.name) = %s OR word_similarity(%s, lower(g.name)) >= %s)",
            (q, q, q, q, q, floor), cap=10)
    except Exception:  # noqa: BLE001  view not readable: the index alone answers, as before
        try:
            reader.conn().rollback()
        except Exception:  # noqa: BLE001
            pass
        return []
    return [Candidate(entity_ref=r["entity_ref"], entity_type="goal", label=r["label"], score=round(float(r["score"]), 4),
                      method="exact" if float(r["score"]) >= 1.0 else "fuzzy", detail={"source": "kb.v_goal"})
            for r in rows]


def resolve_entity(reader: KBReader, text: str, allowed_types: Optional[Sequence[str]] = None, *,
                   type_priority: Sequence[str] = (), prefer_refs: Iterable[str] = (),
                   prefer_dept: Optional[str] = None, embedder: Optional[Embedder] = None, model: Optional[str] = None) -> Resolution:
    q = norm(text)
    if not q:
        return Resolution(text=text, decision="NO_MATCH")
    qc = q.replace(" ", "")
    prefer = set(prefer_refs)
    tsql, targs = _types_sql(allowed_types)

    # 1. exact: a code, a title, an alias or a curated nickname
    rows, _ = reader.rows("SELECT entity_ref, entity_type, label, detail FROM kb.entity_search "
                          f"WHERE (%s = ANY(aliases) OR %s = ANY(aliases)){tsql} ORDER BY entity_ref",
                          [q, qc, *targs], cap=50)
    overlay = _goal_overlay(reader, q, float(config.get("resolve.trigram_min")), allowed_types)
    exact_goals = [c for c in overlay if c.method == "exact"]
    if rows or exact_goals:
        cands = [Candidate(entity_ref=r["entity_ref"], entity_type=r["entity_type"], label=r["label"], score=1.0,
                           method="exact", detail=r["detail"] or {}) for r in rows] + exact_goals
        res = _decide(text, cands, 1.0, type_priority, prefer, prefer_dept, "exact")
        if res is not None:
            return res

    # a code that is not in the KB is a miss, not a near miss: "ESO207" must not become "ESO204"
    if CODE.match(text.strip().upper()):
        return Resolution(text=text, decision="NO_MATCH")
    # a code inside a longer mention ("prerequisites does CHE413 have") decides the course: the one it names, or none.
    # Fuzzy matching sent CHE413 (not in the KB) to MTH741, whose title holds "Prerequisites: ..." (review 3 Q39)
    codes = [c.replace(" ", "") for c in CODE_IN.findall(text)]  # as typed: "top 100" is not a code
    if codes and (not allowed_types or "course" in allowed_types):
        rows, _ = reader.rows("SELECT entity_ref, entity_type, label, detail FROM kb.entity_search WHERE entity_ref = "
                              "ANY(%s)", ([f"course:{c}" for c in codes],), cap=5)
        if not rows:
            return Resolution(text=text, decision="NO_MATCH")
        r = rows[0]
        return Resolution(text=text, decision="RESOLVED", method="exact", candidates=[Candidate(  # type: ignore[arg-type]
            entity_ref=r["entity_ref"], entity_type=r["entity_type"], label=r["label"], score=1.0, method="exact",
            detail=r["detail"] or {})])
    if len(q) < 3:
        return Resolution(text=text, decision="NO_MATCH")

    # 2. fuzzy: the mention against the best-matching stretch of each entry, plus closeness to the whole label
    floor = config.get("resolve.trigram_min")
    rows, _ = reader.rows(
        "SELECT entity_ref, entity_type, label, detail, word_similarity(%s, search_text) AS ws, "
        "similarity(%s, lower(label)) AS ls FROM kb.entity_search "
        f"WHERE word_similarity(%s, search_text) >= %s{tsql} "
        "ORDER BY word_similarity(%s, search_text) DESC, entity_ref LIMIT 40",
        [q, q, q, floor, *targs, q], cap=40)
    cands = [Candidate(entity_ref=r["entity_ref"], entity_type=r["entity_type"], label=r["label"],
                       score=round(0.6 * r["ws"] + 0.4 * r["ls"], 4), method="fuzzy", detail=r["detail"] or {})
             for r in rows]
    cands += [c for c in overlay if c.method == "fuzzy" and c.entity_ref not in {x.entity_ref for x in cands}]
    # Every word of the mention in two entries: the shorter label must not win on length alone ("statistics" went
    # to "Probability & Statistics" over "Statistics (regression ...)" by 0.79 to 0.68). Full matches tie at the best
    # full score, so the usual tie-breaks decide (wanted type, the student's context, own department) or it is asked.
    full = [c for c, r in zip(cands, rows) if r["ws"] >= 0.999]
    if len(full) > 1:
        best = max(c.score for c in full)
        for c in full:
            c.score = best
    res = _decide(text, cands, floor, type_priority, prefer, prefer_dept, "fuzzy")
    if res is not None and res.decision == "AMBIGUOUS" and embedder is not None and model:
        res = _settle_by_meaning(reader, text, res, embedder, model) or res
    if res is not None:
        return res

    # 3. embeddings, only if this model has vectors (no provider call otherwise)
    if embedder is not None and model:
        data = VECTORS.get(reader, model)
        if data:
            qv = _qvec(embedder, text)
            if qv is not None:
                import numpy as np
                refs_all, types_all, m = data
                idx = np.nonzero(np.isin(types_all, list(allowed_types)))[0] if allowed_types else np.arange(len(refs_all))
                sims = m[idx] @ qv
                order = idx[np.argsort(-sims)[:40]]
                score_of = dict(zip(idx.tolist(), sims.tolist()))
                scored = [(score_of[i], refs_all[i]) for i in order.tolist()]
                refs = [ref for _, ref in scored]
                meta = {r["entity_ref"]: r for r in reader.rows(
                    "SELECT entity_ref, entity_type, label, detail FROM kb.entity_search "
                    f"WHERE entity_ref = ANY(%s){tsql}", [refs, *targs], cap=40)[0]}
                cands = [Candidate(entity_ref=ref, entity_type=meta[ref]["entity_type"], label=meta[ref]["label"],
                                   score=round(s, 4), method="embedding", detail=meta[ref]["detail"] or {})
                         for s, ref in scored if ref in meta]
                # one word by meaning alone ("videos" -> a presentation skill at 0.43) needs a stronger match
                floor = config.get("resolve.embedding_min") if len(q.split()) > 1 else \
                    max(config.get("resolve.embedding_min"), config.get("resolve.embedding_min_one_word"))
                res = _decide(text, cands, floor, type_priority, prefer, prefer_dept, "embedding")
                if res is not None:
                    return res
    return Resolution(text=text, decision="NO_MATCH")
