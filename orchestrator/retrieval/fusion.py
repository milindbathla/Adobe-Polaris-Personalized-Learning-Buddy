"""Fused material search (D110): which lectures cover what the student asked?

Four candidate lists over kb.v_material (one row per NPTEL lecture with a real summary), merged by reciprocal rank
fusion, so no leg's score scale has to be calibrated against another's:

  direct    structured: lectures kb.nptel_topic_link ties to the resolved entity's topics (a topic's members, the
            topics that teach a skill, the topics a course owns). Exact, no text matching at all.
  lexical   Postgres full-text search (weighted title > key concepts > summary > course title, any content word of
            the question), with a trigram rescue for typos when full-text finds little.
  semantic  cosine of the question's vector against the stored lecture vectors (kb.nptel_embedding). The vectors are
            real[] compared in code because the pinned image has no pgvector (R-D3); this leg is one method, so an
            image with pgvector can move it into SQL without touching the rest.
  graph     one hop from the best seeds of the three legs above: the lecture before and after in the same course,
            and lectures linked to the same topic. A paraphrase that only the vector leg finds still pulls in its
            neighbours.

Then a deterministic relevance gate (the "corrective" step, no model call): a lecture is kept only with evidence
from a matching leg (direct link, a full-text hit, or a cosine over ``material.vector_min``); a graph neighbour alone
is kept at most ``graph_only_max`` times. With nothing kept the answer is an honest "not in the material", never a
guess. Every call returns a trace (each leg's ids, the fused scores, why each pick was kept, subsystem health) for
the audit and /api/retrieval/debug.

Cost: no LLM call. The only provider call is the question's embedding, cached per text by hybrid.QueryEmbedder and
shared with entity resolution, so a question that already resolved an entity costs nothing extra.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import defaultdict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

import numpy as np

from . import config
from .db import KBReader

log = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "rrf_k": 60, "per_leg": 30, "seeds": 7, "max_cards": 4, "vector_min": 0.45, "lexical_min": 0.05,
    "trigram_min": 0.6, "trigram_when_below": 5, "graph_only_max": 1, "reload_s": 300, "summary_chars": 220,
    "lexical_cover": 0.6, "fuzzy_term_min": 0.45, "fuzzy_term_len": 5, "fuzzy_candidates": 2000, "vector_band": 0.08, "rare_gate_cos": 0.60, "relax_min_terms": 4, "rare_df_max": 40, "graph_weight": 0.5, "embed_wait_s": 3.0, "question_min": 0.40, "near_band": 0.05, "near_min_terms": 3, "confirm_min": 0.30,
}

# words that say how the student wants it, not what it is about ("explain", "videos", "nptel")
_STOP = set("""a an and or the of to in on for with by from at is are be it its as into about that this these those
what which who whom how why when where do does did can could would should will i me my we our you your please
explain explanation teach tell show give find need want understand learn learning study meaning mean means define
definition example examples video videos lecture lectures nptel course courses class notes material materials watch
some any good best topic topics concept concepts basics basic intro introduction help simple simply
doing going know get got really just also kind sort thing things stuff bit lot""".split())


def cfg(key: str) -> Any:
    try:
        return config.get(f"material.{key}")
    except Exception:  # noqa: BLE001  no material block in thresholds.yaml: the documented defaults
        return DEFAULTS[key]


def content_words(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return list(dict.fromkeys(w for w in words if len(w) >= 3 and w not in _STOP))


def rrf(lists: Sequence[Sequence[str]], k: float, weights: Optional[Sequence[float]] = None
        ) -> list[tuple[str, float]]:
    """Reciprocal rank fusion: score(d) = sum over lists of w / (k + rank). Ties go to the id, so it is stable."""
    scores: dict[str, float] = defaultdict(float)
    for n, ids in enumerate(lists):
        w = weights[n] if weights else 1.0
        for rank, i in enumerate(dict.fromkeys(ids), 1):
            scores[i] += w / (k + rank)
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


# ---------------------------------------------------------------- the vector leg's store
class MaterialVectors:
    """Lecture vectors for one model, loaded once per process as a float32 unit matrix and reloaded when the row
    count changes (checked at most every ``reload_s``). About 31k x 768 floats: ~95 MB, one matrix product per
    question (~10 ms)."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, str], tuple[float, int, list[str], np.ndarray]] = {}
        self._lock = threading.Lock()
        self._loading: set[tuple[str, str]] = set()
        self._pos: dict[tuple[str, str], tuple[list[str], dict[str, int]]] = {}
        self.state: dict[tuple[str, str], str] = {}

    def _count(self, reader: KBReader, model: str) -> int:
        rows, _ = reader.rows("SELECT count(*) AS n FROM kb.nptel_embedding WHERE owner_kind = 'lecture' "
                              "AND model = %s", (model,))
        return int(rows[0]["n"])

    def get(self, reader: KBReader, model: str) -> Optional[tuple[list[str], np.ndarray]]:
        key = (reader.url, model)
        with self._lock:
            hit = self._data.get(key)
        if hit and time.monotonic() - hit[0] < float(cfg("reload_s")):
            return (hit[2], hit[3]) if hit[1] >= 0 else None
        with self._lock:
            if key in self._loading:  # another thread is loading: answer without this leg (or with the old matrix)
                return (hit[2], hit[3]) if hit else None
            self._loading.add(key)
        try:
            return self._load(reader, model, key, hit)
        finally:
            with self._lock:
                self._loading.discard(key)

    def _load(self, reader: KBReader, model: str, key: tuple[str, str], hit: Any
              ) -> Optional[tuple[list[str], np.ndarray]]:
        try:
            n = self._count(reader, model)
            if hit and hit[1] == n:
                with self._lock:
                    self._data[key] = (time.monotonic(), *hit[1:])
                return hit[2], hit[3]
            self.state[key] = "loading"
            # lecture ids are "course#n" (nptel embed) or "course:n" (vectors copied from another model's run)
            rows = reader.bulk("SELECT m.material_id AS owner_id, e.vector FROM kb.nptel_embedding e "
                               "JOIN kb.v_material m ON m.material_id = regexp_replace(e.owner_id, ':(\\d+)$', '#\\1') "
                               "WHERE e.owner_kind = 'lecture' AND e.model = %s", (model,), timeout_ms=60000)
        except Exception as e:  # noqa: BLE001  no table, no grant, timeout: the other legs still answer
            self.state[key] = f"unavailable ({type(e).__name__})"
            log.info("material vectors unavailable: %s", e)
            return self._miss(key)
        if not rows:
            self.state[key] = "no vectors for this model"
            return self._miss(key)
        m = np.asarray([r["vector"] for r in rows], dtype=np.float32)
        norms = np.linalg.norm(m, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        ids = [r["owner_id"] for r in rows]
        with self._lock:
            self._data[key] = (time.monotonic(), n, ids, m / norms)
        self.state[key] = "ready"
        return ids, self._data[key][3]

    def positions(self, reader: KBReader, model: str) -> dict[str, int]:
        """material_id -> row of the loaded matrix (built once per load)."""
        key = (reader.url, model)
        with self._lock:
            hit = self._data.get(key)
            if not hit or hit[1] < 0:
                return {}
            got = self._pos.get(key)
            if got is None or got[0] is not hit[2]:
                got = self._pos[key] = (hit[2], {i: n for n, i in enumerate(hit[2])})
            return got[1]

    def _miss(self, key: tuple[str, str]) -> None:
        """Remember a failed load for ``reload_s`` too, so a missing table is not re-read on every question."""
        with self._lock:
            self._data[key] = (time.monotonic(), -1, [], np.zeros((0, 1), dtype=np.float32))
        return None

    def status(self, reader: KBReader, model: Optional[str]) -> str:
        if not model:
            return "disabled (no embedding model)"
        return self.state.get((reader.url, model), "not loaded")


VECTORS = MaterialVectors()


# ---------------------------------------------------------------- the search
@dataclass
class MaterialResult:
    rows: list[dict[str, Any]] = field(default_factory=list)   # kb.v_material rows, best first, with "via"
    trace: dict[str, Any] = field(default_factory=dict)


def _topic_ids(reader: KBReader, ent: Any) -> list[str]:
    """The topics an entity stands for: a topic's members, the topics that teach a skill, a course's topics."""
    if ent is None:
        return []
    members = [str(m.get("id")) for m in (ent.detail or {}).get("members") or [] if isinstance(m, dict) and m.get("id")]
    own = ent.entity_ref.split(":", 1)[1]
    if ent.entity_type == "topic":
        return list(dict.fromkeys(members or [own]))
    if ent.entity_type == "skill":
        rows, _ = reader.rows(
            "SELECT DISTINCT t.topic_id FROM kb.v_topic t, jsonb_array_elements(coalesce(t.teaches, '[]'::jsonb)) tt "
            "WHERE jsonb_typeof(tt) = 'object' AND tt ->> 'skill_id' = ANY(%s)", (list(dict.fromkeys(members + [own])),),
            cap=200)
        return [r["topic_id"] for r in rows]
    if ent.entity_type == "course":
        rows, _ = reader.rows("SELECT topic_id FROM kb.v_topic WHERE owner_kind = 'course' AND owner_id = %s",
                              (own,), cap=200)
        return [r["topic_id"] for r in rows]
    return []


_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="material-embed")


def _lexical(reader: KBReader, words: list[str], per_leg: int) -> tuple[list[str], dict[str, float], list[str]]:
    """Full-text over title, key concepts, summary and course title. Any term matches, but a lecture covering more of
    the question's terms ranks first and one covering fewer than ``lexical_cover`` of them is dropped: "Bernoulli's
    principle" put the Franck-Condon *principle* first when any one word counted. When every term is needed the
    query is a plain AND, which the GIN index answers directly. A typo rescue by trigram runs when little is found."""
    if not words:
        return [], {}, []
    # the words the English parser keeps (it drops its own stop words), so coverage counts only real terms
    rows, _ = reader.rows("SELECT x FROM unnest(%s::text[]) WITH ORDINALITY AS u(x, o) "
                          "WHERE numnode(plainto_tsquery('english', x)) > 0 ORDER BY o", (words,), cap=50)
    terms = [r["x"] for r in rows]
    lexical: list[str] = []
    lex_score: dict[str, float] = {}
    if terms:
        need = 1 if len(terms) == 1 else int(max(2, -(-len(terms) * float(cfg("lexical_cover")) // 1)))
        if need >= len(terms):
            rows, _ = reader.rows(
                "SELECT material_id, ts_rank_cd(tsv, q, 32) AS r FROM kb.v_material, to_tsquery('english', %s) q "
                "WHERE tsv @@ q ORDER BY r DESC, material_id LIMIT %s", (" & ".join(terms), per_leg), cap=per_leg)
        else:
            rows, _ = reader.rows(
                "WITH t AS (SELECT array_agg(plainto_tsquery('english', x)) AS qs FROM unnest(%s::text[]) x), "
                "c AS (SELECT m.material_id, m.tsv, (SELECT count(*) FROM unnest(t.qs) w WHERE m.tsv @@ w) AS hits "
                "      FROM kb.v_material m, t WHERE m.tsv @@ to_tsquery('english', %s)) "
                "SELECT material_id, hits, ts_rank_cd(tsv, to_tsquery('english', %s), 32) AS r FROM c "
                "WHERE hits >= %s ORDER BY hits DESC, r DESC, material_id LIMIT %s",
                (terms, " | ".join(terms), " | ".join(terms), need, per_leg), cap=per_leg)
        lex_score = {r["material_id"]: float(r["r"]) for r in rows}
        lexical = [i for i, s in lex_score.items() if s >= float(cfg("lexical_min"))]
    if len(lexical) < int(cfg("trigram_when_below")):
        # spelling rescue with the same term coverage as the full-text path: each of the question's terms must match
        # the lecture, exactly (stemmed) or fuzzily on its own (strict word similarity >= fuzzy_term_min, words of fuzzy_term_len letters or more). One fuzzy word
        # alone never admits a lecture, so "stirling approximation" still needs "approximation" as well; and the
        # candidates come from any exact term OR a fuzzy phrase hit, so a lecture titled "Sterling's Formula ... an
        # approximation method for factorials" is found by "stirling's approximation" (benchmark M05).
        tw = (terms or words)[:6]
        phrase = " ".join(tw)
        need_t = 1 if len(tw) == 1 else int(max(2, -(-len(tw) * float(cfg("lexical_cover")) // 1)))
        any_exact = " | ".join(terms) if terms else None
        rows, _ = reader.rows(
            "WITH c AS (SELECT m.material_id, m.search_text, m.tsv FROM kb.v_material m "
            "           WHERE (%s::text IS NOT NULL AND m.tsv @@ to_tsquery('english', %s)) OR %s <%% m.search_text "
            "           LIMIT %s), "
            "z AS (SELECT c.material_id, word_similarity(%s, c.search_text) AS ws, "
            "      (SELECT count(*) FROM unnest(%s::text[]) w WHERE c.tsv @@ plainto_tsquery('english', w) "
            "         OR (length(w) >= %s AND strict_word_similarity(w, c.search_text) >= %s)) AS hits FROM c) "
            "SELECT material_id, ws FROM z WHERE hits >= %s ORDER BY hits DESC, ws DESC, material_id LIMIT %s",
            (any_exact, any_exact, phrase, int(cfg("fuzzy_candidates")), phrase, tw, int(cfg("fuzzy_term_len")),
             float(cfg("fuzzy_term_min")),
             need_t, per_leg), cap=per_leg)
        lexical += [r["material_id"] for r in rows if r["material_id"] not in lexical]
    if not lexical and len(terms) >= int(cfg("relax_min_terms")):
        # a long question whose every lecture misses one of its words ("why are modern aircraft built with a
        # semi-monocoque structure?": no lecture says "monocoque"): one term fewer, once. Short questions keep
        # strict coverage. The vector gate still confirms each word-only pick (confirm_min) (benchmark M06).
        need_r = max(2, int(max(2, -(-len(terms) * float(cfg("lexical_cover")) // 1))) - 1)
        rows, _ = reader.rows(
            "WITH t AS (SELECT array_agg(plainto_tsquery('english', x)) AS qs FROM unnest(%s::text[]) x), "
            "c AS (SELECT m.material_id, m.tsv, (SELECT count(*) FROM unnest(t.qs) w WHERE m.tsv @@ w) AS hits "
            "      FROM kb.v_material m, t WHERE m.tsv @@ to_tsquery('english', %s)) "
            "SELECT material_id, hits, ts_rank_cd(tsv, to_tsquery('english', %s), 32) AS r FROM c "
            "WHERE hits >= %s ORDER BY hits DESC, r DESC, material_id LIMIT %s",
            (terms, " | ".join(terms), " | ".join(terms), need_r, per_leg), cap=per_leg)
        for r in rows:
            lex_score.setdefault(r["material_id"], float(r["r"]))
        lexical += [r["material_id"] for r in rows if float(r["r"]) >= float(cfg("lexical_min"))
                    and r["material_id"] not in lexical]
    return lexical, lex_score, terms


def _graph(reader: KBReader, seeds: list[str], per_leg: int) -> list[str]:
    """One hop from the seeds: the lecture before and after in the same course, and lectures on the same topic,
    ordered by how many seeds reach them."""
    pairs = [(x.split("#", 1)[0], int(x.split("#", 1)[1])) for x in seeds if x.split("#", 1)[-1].isdigit()]
    if not pairs:
        return []
    rows, _ = reader.rows(
        "WITH seed(course_id, n) AS (SELECT * FROM unnest(%s::text[], %s::int[])), "
        "adj AS (SELECT m.material_id AS id, count(*) AS hits, 0.0 AS s FROM seed JOIN kb.v_material m "
        "  ON m.course_id = seed.course_id AND abs(m.lecture_number - seed.n) = 1 GROUP BY 1), "
        "sib AS (SELECT b.course_id || '#' || b.lecture_number AS id, count(DISTINCT a.topic_id) AS hits, "
        "  max(b.score) AS s FROM seed JOIN kb.nptel_topic_link a ON a.course_id = seed.course_id "
        "  AND a.lecture_number = seed.n JOIN kb.nptel_topic_link b ON b.topic_id = a.topic_id GROUP BY 1) "
        "SELECT id, sum(hits) AS hits, max(s) AS s FROM (SELECT * FROM adj UNION ALL SELECT * FROM sib) x "
        "WHERE EXISTS (SELECT 1 FROM kb.v_material m WHERE m.material_id = x.id) AND NOT id = ANY(%s) "
        "GROUP BY id ORDER BY hits DESC, s DESC, id LIMIT %s",
        ([p[0] for p in pairs], [p[1] for p in pairs], seeds, per_leg), cap=per_leg)
    return [r["id"] for r in rows]


def _rare_evidence(reader: KBReader, terms: list[str], ids: list[str]) -> tuple[list[str], set[str]]:
    """The question's rare terms (in at most rare_df_max lectures, exact or by spelling) and which of ``ids`` name
    one of them. Counting uses the full-text index; the fuzzy check runs on ``ids`` only."""
    long = [t for t in terms if len(t) >= int(cfg("fuzzy_term_len"))]
    if not long or not ids:
        return [], set()
    rows, _ = reader.rows(
        "SELECT x, (SELECT count(*) FROM kb.v_material WHERE tsv @@ plainto_tsquery('english', x)) AS df "
        "FROM unnest(%s::text[]) x", (long,), cap=len(long))
    rare = [r["x"] for r in rows if int(r["df"]) <= int(cfg("rare_df_max"))]
    if not rare:
        return [], set()
    got, _ = reader.rows(
        "SELECT material_id FROM kb.v_material m WHERE material_id = ANY(%s) AND EXISTS (SELECT 1 FROM unnest(%s::text[]) w "
        "WHERE m.tsv @@ plainto_tsquery('english', w) OR strict_word_similarity(w, m.search_text) >= %s)",
        (ids, rare, float(cfg("fuzzy_term_min"))), cap=len(ids))
    return rare, {r["material_id"] for r in got}


def semantic_floor(best_cos: float) -> float:
    """Lowest cosine a lecture found by meaning may have: vector_min after a clear match, but down to the gate's
    question_min when even the best lecture is only modestly close (a paraphrase), never above best - vector_band."""
    return max(float(cfg("question_min")), min(float(cfg("vector_min")), best_cos - float(cfg("vector_band"))))


def search(reader: KBReader, question: str, ent: Any = None, *, qvec: Optional[Callable[[str], Any]] = None,
           model: Optional[str] = None, limit: Optional[int] = None, embed_text: Optional[str] = None
           ) -> MaterialResult:
    """Lectures for ``question`` (and the resolved entity ``ent``, if any). ``qvec(text)`` returns the question's
    unit vector or None; ``model`` names the stored vectors to compare against. ``embed_text``: the student's own
    message, embedded instead of ``question`` when it names something itself. The kernel starts that embedding
    while the parse call runs (prefetch), so by the time this runs the vector is usually cached: no wait."""
    t_all = time.perf_counter()
    per_leg, k = int(cfg("per_leg")), float(cfg("rrf_k"))
    limit = limit or int(cfg("max_cards"))
    ms: dict[str, float] = {}
    errors: dict[str, str] = {}
    # The question's own words are the subject. The resolved entity's name stands in only when the question has none
    # ("explain it"): a wrongly resolved entity ("capital of France" -> a skill named "Experience framing") must not
    # steer the text legs. The entity still feeds the direct leg, whose picks need text evidence to lead (below).
    words = content_words(question)
    text = question
    if not words and ent is not None:
        words, text = content_words(ent.label), ent.label
    # the question's embedding (a provider round trip when not cached) runs while the SQL legs do
    vec_text = embed_text if embed_text and len(embed_text) <= 300 and content_words(embed_text) else text
    pending: Optional[Future] = _POOL.submit(qvec, vec_text) if (qvec and model) else None

    # 1. direct: the structured link from the entity's topics, no text matching
    t0 = time.perf_counter()
    topics: list[str] = []
    direct: list[str] = []
    try:
        topics = _topic_ids(reader, ent)
        if topics:
            rows, _ = reader.rows(
                "SELECT l.course_id || '#' || l.lecture_number AS id, max(l.score) AS s FROM kb.nptel_topic_link l "
                "JOIN kb.v_material m ON m.material_id = l.course_id || '#' || l.lecture_number "
                "WHERE l.topic_id = ANY(%s) GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT %s", (topics, per_leg), cap=per_leg)
            direct = [r["id"] for r in rows]
    except Exception as e:  # noqa: BLE001  one leg failing (timeout) must not cost the answer
        errors["direct"] = type(e).__name__
    ms["direct"] = round((time.perf_counter() - t0) * 1000, 1)

    # 2. lexical: any content word, ranked by weighted cover density; trigram rescue when it finds little
    t0 = time.perf_counter()
    lexical: list[str] = []
    lex_score: dict[str, float] = {}
    terms: list[str] = []
    try:
        lexical, lex_score, terms = _lexical(reader, words, per_leg)
    except Exception as e:  # noqa: BLE001
        errors["lexical"] = type(e).__name__
    ms["lexical"] = round((time.perf_counter() - t0) * 1000, 1)

    # 3. semantic: the question's vector against the lecture vectors
    t0 = time.perf_counter()
    semantic: list[str] = []
    cos: dict[str, float] = {}
    vector_status = VECTORS.status(reader, model)
    try:
        qv = pending.result(timeout=float(cfg("embed_wait_s"))) if pending is not None else None
    except Exception as e:  # noqa: BLE001  slow or failed provider: answer from the other legs
        qv, errors["semantic"] = None, type(e).__name__
    sims: Optional[np.ndarray] = None
    ids: list[str] = []
    if qv is not None:
        data = VECTORS.get(reader, str(model))
        vector_status = VECTORS.status(reader, model)
        if data is not None:
            ids, m = data
            sims = m @ np.asarray(qv, dtype=np.float32)
            top = np.argsort(-sims)[:per_leg]
            # the floor is vector_min for a clear match, but never above the gate's own question_min when the best
            # cosine is modest: a paraphrase ("why do tall buildings sway in an earthquake", best 0.42) is on topic
            # for the gate yet every lecture sat under 0.45, so the semantic leg returned nothing (benchmark P01)
            best_cos = float(sims.max()) if len(sims) else 0.0
            floor = semantic_floor(best_cos)
            cos = {ids[i]: round(float(sims[i]), 4) for i in top.tolist()}
            semantic = [i for i, s in cos.items() if s >= floor]
    elif qvec and model:
        vector_status = "question not embedded (too short, or the provider is cooling down)"
    ms["semantic"] = round((time.perf_counter() - t0) * 1000, 1)

    # 4. graph: one hop from the best seeds (neighbouring lectures, lectures on the same topic)
    t0 = time.perf_counter()
    seeds = [i for i, _ in rrf([direct, lexical, semantic], k)][:int(cfg("seeds"))]
    graph: list[str] = []
    try:
        graph = _graph(reader, seeds, per_leg)
    except Exception as e:  # noqa: BLE001
        errors["graph"] = type(e).__name__
    ms["graph"] = round((time.perf_counter() - t0) * 1000, 1)

    # fuse, then keep only what a matching leg supports. Lectures with text or meaning evidence (full-text or
    # vector) come first in fused order; then ones with only the topic link (it trusts the resolved entity, which
    # can be wrong); a graph neighbour alone fills at most graph_only_max of what is left.
    fused = rrf([direct, lexical, semantic, graph], k, [1.0, 1.0, 1.0, float(cfg("graph_weight"))])
    legs = {"direct": set(direct), "lexical": set(lexical), "semantic": set(semantic), "graph": set(graph)}
    via_of = {i: [name for name, ids in legs.items() if i in ids] for i, _ in fused}
    score_of = dict(fused)
    gate = "no vectors: text legs only"
    if sims is not None:
        # The vectors judge the text matches (measured 2026-12-04 on 31.7k lectures, text-embedding-3-small): an
        # off-topic question ("capital of France", "cook pasta") peaks at 0.22-0.34 over the whole material, a real
        # one at 0.57-0.76. Below question_min nothing is shown; a lecture found only by words must clear confirm_min
        # ("France" stems to "franc", the currency, and matched International Capital Flows).
        best = float(sims.max()) if len(sims) else 0.0
        # near miss (D115): "why do tall buildings sway during an earthquake" peaks at 0.394 while 15 lectures on
        # earthquake engineering match its words. Just under question_min, a question of near_min_terms+ terms keeps
        # its word matches only (each still clears confirm_min); off-topic questions peak at 0.34, under the band.
        near = (float(cfg("question_min")) - float(cfg("near_band")) <= best < float(cfg("question_min"))
                and len(terms) >= int(cfg("near_min_terms")) and bool(lexical))
        if best < float(cfg("question_min")) and not near:
            fused, gate = [], f"rejected: best cosine {best:.3f} < question_min"
        else:
            pos = VECTORS.positions(reader, str(model))
            for i, _ in fused:
                if i not in cos and i in pos:
                    cos[i] = round(float(sims[pos[i]]), 4)
            if near:
                fused = [(i, s) for i, s in fused if "lexical" in via_of.get(i, [])]
            weak = {i for i, _ in fused if "semantic" not in via_of.get(i, []) and cos.get(i, 1.0) < float(cfg("confirm_min"))}
            fused = [(i, s) for i, s in fused if i not in weak]
            gate = (f"near miss: best cosine {best:.3f} just under question_min; kept {len(fused)} word matches"
                    if near else
                    f"passed: best cosine {best:.3f}; {len(weak)} word-only matches dropped below confirm_min")
    evidence = [i for i, _ in fused if {"lexical", "semantic"} & set(via_of[i])]
    rare: list[str] = []
    if sims is not None and fused and float(sims.max()) < float(cfg("rare_gate_cos")):
        # a modest best cosine means meaning alone can't tell "Stirling's approximation" from "pseudo steady-state
        # approximation". Then a lecture that names the question's rare word (few lectures do) and covers the
        # question's terms (lexical leg) goes first. Reorder only, never drop: an uncommon word can be incidental
        # ("sway" in the earthquake question), and the semantic picks stay as they were (benchmark M05).
        try:
            rare, rare_hit = _rare_evidence(reader, terms or words, evidence)
            first = [i for i in evidence if i in rare_hit and "lexical" in via_of[i]]
            evidence = first + [i for i in evidence if i not in first]
        except Exception as e:  # noqa: BLE001  the order stays as fused
            errors["rare"] = type(e).__name__
    linked = [i for i, _ in fused if "direct" in via_of[i] and i not in evidence]
    hop = [i for i, _ in fused if via_of[i] == ["graph"]][:int(cfg("graph_only_max"))]
    picked = [(i, score_of[i], via_of[i]) for i in (evidence + linked + hop)[:limit]]
    rows_out: list[dict[str, Any]] = []
    if picked:
        got, _ = reader.rows(
            "SELECT material_id, course_id, lecture_number, title, course_title, department, summary, key_concepts, "
            "video_url, source_type, source_url, ingest_run_id, as_of_semester FROM kb.v_material "
            "WHERE material_id = ANY(%s)", ([p[0] for p in picked],), cap=limit)
        by_id = {r["material_id"]: r for r in got}
        for i, s, via in picked:
            if i in by_id:
                rows_out.append({**by_id[i], "rrf": round(s, 5), "via": via, "cosine": cos.get(i),
                                 "lexical": round(lex_score[i], 4) if i in lex_score else None})
    trace = {
        "query": question, "terms": terms or words,
        "filters": {"entity": ent.entity_ref if ent is not None else None, "topics": len(topics)},
        "direct": direct[:20], "lexical": lexical[:20], "semantic": [[i, cos[i]] for i in semantic[:20]],
        "graph": graph[:20], "seeds": seeds,
        "rrf": [[i, round(s, 5)] for i, s in fused[:20]],
        "selected": [{"id": r["material_id"], "via": r["via"], "rrf": r["rrf"]} for r in rows_out],
        "vector_status": vector_status, "graph_status": "ready" if seeds else "no seeds", "errors": errors,
        "gate": gate, "rare_terms": rare,
        "ms": {**ms, "total": round((time.perf_counter() - t_all) * 1000, 1)},
    }
    return MaterialResult(rows=rows_out, trace=trace)


def warm(reader: KBReader, model: Optional[str]) -> None:
    """Load the lecture vectors in the background at start-up, so the first question does not pay for it."""
    if not model:
        return

    def run() -> None:
        own = KBReader(reader.url)  # its own connection: the chat reader stays free while ~31k rows load
        try:
            VECTORS.get(own, str(model))
        except Exception as e:  # noqa: BLE001
            log.info("material vectors: warm-up failed (%s)", type(e).__name__)
        finally:
            own.close()

    threading.Thread(target=run, name="material-vectors", daemon=True).start()
