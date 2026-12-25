"""Hybrid matching: the existing lexical scores plus cosine similarity on stored vectors (D84).

Every site that matched student text by word overlap keeps its lexical score and its old cut-off, and gains a
vector leg: an item passes when either leg clears its floor, and passing items are ordered by reciprocal rank fusion
of the two legs. So with no vectors (offline harness, provider down, model not configured) every caller behaves
exactly as before, and a vector can add recall but never removes a lexical hit.

Vectors are never computed for KB text at chat time: courses, topics, goals and skills come from
kb.entity_embedding, rules from kb.text_embedding, facts from the fact itself and episodes from
orchestrator.memory_embedding. Only the student's own text (and small per-student sets such as persona entries,
cached by text) is embedded at run time, through LiteLLM (CLAUDE.md section 2).

Calibration for openai/text-embedding-3-small at 768 dims (2026-12-02): unrelated text 0.12-0.33, related 0.45-0.66,
and the single top vector hit is often wrong, which is why vectors rank alongside the lexical leg instead of deciding.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Hashable, Iterable, Mapping, Optional, Sequence

import numpy as np

log = logging.getLogger(__name__)

EmbedFn = Callable[[list[str]], Optional[list[list[float]]]]

DEFAULTS: dict[str, Any] = {
    "rrf_k": 60, "entity_min": 0.50, "rule_min": 0.50, "rule_band": 0.04, "memory_min": 0.42,
    "rerank_weight": 0.5, "tie_margin": 0.03, "query_cache": 4096, "cooldown_s": 300,
}


def cfg(key: str) -> Any:
    try:
        from orchestrator.retrieval import config
        return config.get(f"hybrid.{key}")
    except Exception:  # noqa: BLE001  no hybrid block in thresholds.yaml: the documented defaults
        return DEFAULTS[key]


def _unit(v: Sequence[float]) -> Optional[np.ndarray]:
    a = np.asarray(v, dtype=np.float32)
    n = float(np.linalg.norm(a))
    return a / n if n else None


def norm_label(s: Any) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


_STOP = set("the a an and or of to in on for with my me i is are was be it this that what how do does can".split())


def too_short(text: str) -> bool:
    """One content word embeds unreliably: "entropy" sat closer to "Functions" (0.605) than to "Physical entropy"
    (0.594). Word matching handles a single word well, so the vector leg needs at least two content words."""
    import re
    return len([w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 3 and w not in _STOP]) < 2


def text_hash(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- the student's text -> vectors
class QueryEmbedder:
    """Embeds short texts through the given LiteLLM-backed function, with an LRU cache by text and a cool-down
    after a failure so a provider outage costs one slow call, not one per turn."""

    def __init__(self, fn: EmbedFn, model: Optional[str] = None):
        self.fn, self.model = fn, model
        self._cache: "OrderedDict[str, np.ndarray]" = OrderedDict()
        self._lock = threading.Lock()
        self._down_until = 0.0

    def many(self, texts: Iterable[str]) -> dict[str, np.ndarray]:
        want = list(dict.fromkeys(t.strip() for t in texts if t and t.strip()))
        out: dict[str, np.ndarray] = {}
        with self._lock:
            for t in want:
                if t in self._cache:
                    self._cache.move_to_end(t)
                    out[t] = self._cache[t]
        todo = [t for t in want if t not in out]
        if todo and time.monotonic() >= self._down_until:
            try:
                vecs = self.fn(todo)
            except Exception as e:  # noqa: BLE001
                log.info("hybrid: embedding failed (%s); lexical only for a while", type(e).__name__)
                vecs = None
            if not vecs or len(vecs) != len(todo):
                self._down_until = time.monotonic() + float(cfg("cooldown_s"))
            else:
                with self._lock:
                    for t, v in zip(todo, vecs):
                        u = _unit(v)
                        if u is not None:
                            out[t] = self._cache[t] = u
                    while len(self._cache) > int(cfg("query_cache")):
                        self._cache.popitem(last=False)
        return out

    def one(self, text: str) -> Optional[np.ndarray]:
        return self.many([text]).get((text or "").strip())


# ---------------------------------------------------------------- stored KB vectors
class VectorBank:
    """Stored vectors, loaded once per process as float32 unit rows. ``rows(sql, params)`` returns dict rows (the
    chat's read-only KB reader)."""

    def __init__(self, rows: Callable[[str, Sequence[Any]], list[dict[str, Any]]], model: str):
        self.rows, self.model = rows, model
        self._lock = threading.Lock()
        self._ent: Optional[dict[str, np.ndarray]] = None
        self._members: dict[str, str] = {}
        self._rules: Optional[dict[str, np.ndarray]] = None

    def _load_entities(self) -> None:
        # only the types chat matches by name; NPTEL resource rows (~18k) stay out of memory
        got = self.rows("SELECT s.entity_ref, s.detail, e.vector FROM kb.entity_embedding e JOIN kb.entity_search s "
                        "USING (entity_ref) WHERE e.model = %s AND s.entity_type IN "
                        "('course', 'topic', 'goal', 'skill', 'role_track', 'career')", (self.model,))
        ent: dict[str, np.ndarray] = {}
        members: dict[str, str] = {}
        for r in got:
            u = _unit(r["vector"])
            if u is None:
                continue
            ent[r["entity_ref"]] = u
            for m in (r.get("detail") or {}).get("members") or []:
                if isinstance(m, dict) and m.get("id"):
                    members.setdefault(str(m["id"]), r["entity_ref"])
        self._ent, self._members = ent, members

    def entity(self, ref: str) -> Optional[np.ndarray]:
        """``course:CHE221``, ``goal:g_x``; a topic or skill id that is a member of a merged entry also resolves."""
        with self._lock:
            if self._ent is None:
                self._load_entities()
        assert self._ent is not None
        if ref in self._ent:
            return self._ent[ref]
        kind, _, oid = ref.partition(":")
        alias = self._members.get(oid)
        return self._ent.get(alias) if alias else None

    def rules(self) -> dict[str, np.ndarray]:
        with self._lock:
            if self._rules is None:
                got = self.rows("SELECT owner_id, vector FROM kb.text_embedding WHERE owner_kind = 'rule' "
                                "AND model = %s", (self.model,))
                self._rules = {r["owner_id"]: u for r in got if (u := _unit(r["vector"])) is not None}
        return self._rules

    def labels(self, entity_type: str) -> dict[str, np.ndarray]:
        """Normalised label -> vector for one entity type (the assessment engine matches syllabus lines by text)."""
        cache = self.__dict__.setdefault("_labels", {})
        with self._lock:
            if entity_type not in cache:
                got = self.rows("SELECT s.label, e.vector FROM kb.entity_embedding e JOIN kb.entity_search s "
                                "USING (entity_ref) WHERE e.model = %s AND s.entity_type = %s", (self.model, entity_type))
                cache[entity_type] = {norm_label(r["label"]): u for r in got if (u := _unit(r["vector"])) is not None}
        return cache[entity_type]

    def questions(self, ids: Sequence[str]) -> dict[str, np.ndarray]:
        if not ids:
            return {}
        got = self.rows("SELECT owner_id, vector FROM kb.text_embedding WHERE owner_kind = 'question' "
                        "AND model = %s AND owner_id = ANY(%s)", (self.model, list(ids)))
        return {r["owner_id"]: u for r in got if (u := _unit(r["vector"])) is not None}


# ---------------------------------------------------------------- fusion
def cosines(qv: Optional[np.ndarray], vecs: Mapping[Hashable, Optional[np.ndarray]]) -> dict[Hashable, float]:
    if qv is None:
        return {}
    keys = [k for k, v in vecs.items() if v is not None]
    if not keys:
        return {}
    m = np.stack([vecs[k] for k in keys])
    s = m @ qv
    return {k: float(x) for k, x in zip(keys, s)}


def fuse(lex: Mapping[Hashable, float], cos: Mapping[Hashable, float], lex_floor: float, vec_floor: float
         ) -> list[tuple[Hashable, float]]:
    """Items that clear either floor, ordered by reciprocal rank fusion of the two legs. The returned score is on the
    lexical scale, so callers keep their own cut-offs: the lexical score, or for a vector-only hit its cosine mapped
    from [vec_floor, 1] onto [lex_floor, 1]."""
    k = float(cfg("rrf_k"))
    keep = {i for i, s in lex.items() if s >= lex_floor} | {i for i, s in cos.items() if s >= vec_floor}
    if not keep:
        return []
    lr = {i: n for n, (i, _) in enumerate(sorted(((i, lex.get(i, 0.0)) for i in keep), key=lambda x: -x[1]))}
    cr = {i: n for n, (i, _) in enumerate(sorted(((i, cos.get(i, -1.0)) for i in keep), key=lambda x: -x[1]))}

    def rrf(i: Hashable) -> float:
        s = 1.0 / (k + lr[i]) if lex.get(i, 0.0) >= lex_floor else 0.0
        return s + (1.0 / (k + cr[i]) if cos.get(i, -1.0) >= vec_floor else 0.0)

    def score(i: Hashable) -> float:
        lx, c = lex.get(i, 0.0), cos.get(i, -1.0)
        mapped = lex_floor + (c - vec_floor) * (1.0 - lex_floor) / max(1e-6, 1.0 - vec_floor) if c >= vec_floor else 0.0
        return round(max(lx, min(1.0, mapped)), 4)

    return [(i, score(i)) for i in sorted(keep, key=lambda i: (-rrf(i), -score(i), str(i)))]


# ---------------------------------------------------------------- process-wide wiring
class Hybrid:
    def __init__(self, embedder: Optional[QueryEmbedder], bank: Optional[VectorBank]):
        self.embedder, self.bank = embedder, bank

    def qvec(self, text: str) -> Optional[np.ndarray]:
        if not self.embedder or too_short(text):
            return None
        return self.embedder.one(text)

    def texts(self, texts: Iterable[str]) -> dict[str, np.ndarray]:
        return self.embedder.many(texts) if self.embedder else {}

    def rank_texts(self, query: str, items: Mapping[Hashable, str], lex: Mapping[Hashable, float],
                   lex_floor: float, vec_floor: Optional[float] = None) -> list[tuple[Hashable, float]]:
        """For small per-student sets with no stored vectors (persona entries, goal names): embed by text, cached."""
        if not items:  # nothing to rank: no embedding call for the query either (latency report, D86)
            return []
        vf = float(cfg("memory_min")) if vec_floor is None else vec_floor
        qv = self.qvec(query)
        vec = self.texts(items.values()) if qv is not None else {}
        cos = cosines(qv, {i: vec.get((t or "").strip()) for i, t in items.items()})
        return fuse(lex, cos, lex_floor, vf)


_CURRENT: Optional[Hybrid] = None


def configure(h: Optional[Hybrid]) -> None:
    global _CURRENT
    _CURRENT = h


def current() -> Optional[Hybrid]:
    return _CURRENT


def text_scores(query: str, items: Mapping[Hashable, str], lex: Callable[[str, str], float]
                ) -> dict[Hashable, float]:
    """Every item's score on the lexical scale: its lexical score, or a stronger meaning match mapped onto it. For
    callers that sort by a score and apply their own cut-offs (persona memory ranking)."""
    lx = {i: lex(query or "", t) for i, t in items.items()}
    return dict(rank_texts(query or "", items, lx, -1.0))


def rank_texts(query: str, items: Mapping[Hashable, str], lex: Mapping[Hashable, float], lex_floor: float,
               vec_floor: Optional[float] = None) -> list[tuple[Hashable, float]]:
    """Lexical-only when hybrid is not configured: the old behaviour, same order and scores."""
    h = current()
    if h is None or h.embedder is None:
        return [(i, round(s, 4)) for i, s in sorted(lex.items(), key=lambda x: (-x[1], str(x[0]))) if s >= lex_floor]
    return h.rank_texts(query, items, lex, lex_floor, vec_floor)
