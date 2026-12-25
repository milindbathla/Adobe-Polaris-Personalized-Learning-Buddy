"""D110: fused material search (the memory outbox, tombstone, parse-context and replay tests left with the old chat stack).

Database tests use a fresh seeded Postgres (TEST_DATABASE_URL) and skip without one; the rest run offline.
"""
from __future__ import annotations

import json
from typing import Any

import numpy as np
import psycopg
import pytest

from orchestrator.retrieval import fusion
from orchestrator.retrieval.models import Candidate

from .conftest import SID

DIM = 4
# a tiny lecture set: two Bernoulli lectures, a decoy that shares only "principle", a neighbour, an unrelated one
LECTURES = [
    ("C1", 1, "Fluid statics", "Pressure in a fluid at rest and manometers.", ["pressure"], [0.9, 0.1, 0, 0]),
    ("C1", 2, "Bernoulli principle", "Bernoulli's principle relates pressure and velocity along a streamline.",
     ["Bernoulli equation"], [1, 0, 0, 0]),
    ("C1", 3, "Applications of the Bernoulli principle", "Venturi meters and pitot tubes from Bernoulli's principle.",
     ["venturi"], [0.95, 0.05, 0, 0]),
    ("C2", 1, "The Franck-Condon principle", "Vibronic transitions and the Franck-Condon principle.",
     ["spectroscopy"], [0, 1, 0, 0]),
    ("C3", 1, "Supply chains", "Inventory and logistics in supply chains.", ["inventory"], [0, 0, 1, 0]),
]
MODEL = "test/model"


@pytest.fixture
def material_db(seeded_db_url):
    with psycopg.connect(seeded_db_url, autocommit=True) as c:
        for cid, title in (("C1", "Fluid Mechanics"), ("C2", "Molecular Spectroscopy"), ("C3", "Operations")):
            c.execute("INSERT INTO kb.nptel_course (course_id, id_kind, title, department, total_lectures, source_type) "
                      "VALUES (%s, 'nptel', %s, 'ME', 3, 'open_resource')", (cid, title))
        for cid, n, title, summary, concepts, vec in LECTURES:
            c.execute("INSERT INTO kb.nptel_lecture (course_id, lecture_number, title, summary, summary_quality, "
                      "link_kind, key_concepts, ord, source_type) VALUES (%s, %s, %s, %s, 'ok', 'video', %s, %s, "
                      "'open_resource')",
                      (cid, n, title, summary, json.dumps(concepts), n))
            # one id in each stored format: "course#n" and "course:n" (vectors copied from another run)
            oid = f"{cid}#{n}" if n % 2 else f"{cid}:{n}"
            c.execute("INSERT INTO kb.nptel_embedding (owner_kind, owner_id, model, text_hash, dims, vector) "
                      "VALUES ('lecture', %s, %s, 'h', %s, %s)", (oid, MODEL, DIM, [float(x) for x in vec]))
        c.execute("INSERT INTO kb.nptel_topic_link (course_id, lecture_number, topic_id, score, rank, method, model) "
                  "VALUES ('C1', 3, 't_bern', 0.9, 1, 'test', %s)", (MODEL,))
        c.execute("REFRESH MATERIALIZED VIEW kb.v_material")
    fusion.VECTORS._data.clear()
    yield seeded_db_url
    fusion.VECTORS._data.clear()


def _reader(url: str):
    from orchestrator.retrieval.db import KBReader
    return KBReader(url)


def _qvec(vec: list[float]):
    v = np.asarray(vec, dtype=np.float32)
    return lambda text: v / np.linalg.norm(v)


# ---------------------------------------------------------------- fusion (offline parts)
def test_rrf_sums_reciprocal_ranks_and_weights():
    out = dict(fusion.rrf([["a", "b"], ["b", "c"]], 60, [1.0, 0.5]))
    assert out["b"] == pytest.approx(1 / 62 + 0.5 / 61)
    assert list(dict(fusion.rrf([["a", "b"], ["b", "c"]], 60))) == ["b", "a", "c"]


def test_content_words_drop_how_the_student_asks():
    assert fusion.content_words("Can you explain NPTEL videos on Bernoulli's principle?") == ["bernoulli", "principle"]


def test_retrieval_plans_accept_material_search():
    from orchestrator.retrieval.service import _load_plans
    plans = _load_plans()  # refuses a tool whose docstring does not list the plan
    assert "material_search" in plans["WHERE_TAUGHT"]["tools"]["none"]


# ---------------------------------------------------------------- fusion (database)
def test_more_of_the_question_ranks_first_and_vectors_confirm(material_db):
    r = _reader(material_db)
    res = fusion.search(r, "which lecture explains bernoulli's principle", qvec=_qvec([1, 0, 0, 0]), model=MODEL)
    ids = [x["material_id"] for x in res.rows]
    assert ids[:2] in (["C1#2", "C1#3"], ["C1#3", "C1#2"])   # both terms, close in meaning
    assert "C2#1" not in ids                                 # shares only "principle", far in meaning
    tr = res.trace
    assert {"direct", "lexical", "semantic", "graph", "rrf", "selected", "vector_status", "ms", "gate"} <= set(tr)
    assert tr["vector_status"] == "ready" and tr["gate"].startswith("passed")


def test_off_topic_question_gets_nothing_rather_than_a_guess(material_db):
    r = _reader(material_db)
    res = fusion.search(r, "what is the capital of france", qvec=_qvec([0, 0, 0, 1]), model=MODEL)
    assert res.rows == [] and res.trace["gate"].startswith("rejected")


def test_without_vectors_the_text_legs_still_answer(material_db):
    res = fusion.search(_reader(material_db), "bernoulli principle")  # no embedder: lexical + graph only
    assert res.rows and res.rows[0]["material_id"].startswith("C1#")
    assert res.trace["gate"] == "no vectors: text legs only"


def test_direct_leg_follows_the_entity_topic_links_but_text_evidence_leads(material_db):
    r = _reader(material_db)
    ent = Candidate(entity_ref="topic:t_bern", entity_type="topic", label="Bernoulli", score=1.0, method="exact",
                    detail={"members": [{"id": "t_bern"}]})
    res = fusion.search(r, "explain it", ent, qvec=_qvec([1, 0, 0, 0]), model=MODEL)
    assert res.trace["direct"] == ["C1#3"]
    assert res.rows[0]["material_id"] in ("C1#2", "C1#3")
    assert all("semantic" in x["via"] or "lexical" in x["via"] or "direct" in x["via"] for x in res.rows[:2])


def test_a_failing_leg_does_not_cost_the_answer(material_db, monkeypatch):
    def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("timeout")
    monkeypatch.setattr(fusion, "_graph", boom)
    res = fusion.search(_reader(material_db), "bernoulli principle", qvec=_qvec([1, 0, 0, 0]), model=MODEL)
    assert res.rows and res.trace["errors"] == {"graph": "RuntimeError"}


def test_material_tool_cards_cite_the_lecture(material_db):
    from datetime import datetime
    from orchestrator.retrieval.models import StudentContext
    from orchestrator.retrieval.tools import Runtime, material_search
    rt = Runtime(reader=_reader(material_db), ctx=StudentContext(student_id=SID), now=datetime.now())
    out = material_search(rt, None, {"question": "bernoulli principle"})
    assert out.cards and out.cards[0].entity_type == "lecture"
    assert out.cards[0].text.startswith("Lecture ") and "Fluid Mechanics" in out.cards[0].text
    assert out.lead == "Lectures that match your question:"
    empty = material_search(rt, None, {"question": "zzzz qqqq"})
    assert empty.empty_reason == "NOT_IN_KB" and not empty.cards


# ---------------------------------------------------------------- retrieval-quality fixes (RAG audit)
def test_semantic_floor_relaxes_for_a_modest_best_match_and_keeps_vector_min_for_a_clear_one():
    """P01: the earthquake paraphrase had best cosine 0.42, so the 0.45 floor emptied the semantic leg although
    the gate had passed the question as on topic."""
    assert fusion.semantic_floor(0.82) == pytest.approx(fusion.cfg("vector_min"))
    assert fusion.semantic_floor(0.416) == pytest.approx(fusion.cfg("question_min"))
    assert fusion.semantic_floor(0.50) == pytest.approx(max(fusion.cfg("question_min"), 0.50 - fusion.cfg("vector_band")))
    assert fusion.semantic_floor(0.1) >= fusion.cfg("question_min")  # never below the off-topic gate


def test_spelling_rescue_needs_every_term_so_one_fuzzy_word_does_not_admit_a_lecture(material_db):
    """M05: the KB's Stirling lecture is titled 'Sterling's Formula'. 'stirling approximation' must find it (fuzzy
    'stirling' + exact 'approximation') but not a lecture that only has the one word."""
    with psycopg.connect(material_db, autocommit=True) as c:
        c.execute("INSERT INTO kb.nptel_course (course_id, id_kind, title, department, total_lectures, source_type) "
                  "VALUES ('C9', 'nptel', 'Combinatorics', 'MA', 3, 'open_resource')")
        for n, title, summary in ((1, "Sterling's Formula and Binomial Coefficients",
                                   "Sterling's formula, an approximation method for large factorials."),
                                  (2, "Stirling Numbers of the Second Kind", "Partitions of a set into blocks."),
                                  (3, "Approximation Algorithms", "Greedy and LP rounding for covering problems.")):
            c.execute("INSERT INTO kb.nptel_lecture (course_id, lecture_number, title, summary, summary_quality, "
                      "link_kind, key_concepts, ord, source_type) VALUES ('C9', %s, %s, %s, 'ok', 'video', '[]', %s, "
                      "'open_resource')", (n, title, summary, n))
        c.execute("REFRESH MATERIAL"+"IZED VIEW kb.v_material")
    rows = {r["material_id"]: r["via"] for r in fusion.search(_reader(material_db), "explain stirling's approximation", None).rows}
    assert "lexical" in rows["C9#1"]            # fuzzy 'stirling' + exact 'approximation' on the same lecture
    # one word alone is not text evidence (a neighbour may still appear as a graph hop, never as a word match)
    assert "lexical" not in rows.get("C9#2", []) and "lexical" not in rows.get("C9#3", [])
    short = fusion.search(_reader(material_db), "LU factorisation", None).rows
    assert all("lexical" not in r["via"] for r in short if r["material_id"].startswith("C9"))  # "LU" is never fuzzy


def test_long_question_with_one_unmatched_word_retries_with_one_term_fewer(material_db):
    """M06: no lecture says "monocoque", so strict coverage found nothing for a 6-term question."""
    with psycopg.connect(material_db, autocommit=True) as c:
        c.execute("INSERT INTO kb.nptel_course (course_id, id_kind, title, department, total_lectures, source_type) "
                  "VALUES ('C8', 'nptel', 'Aircraft Structures', 'AE', 1, 'open_resource')")
        c.execute("INSERT INTO kb.nptel_lecture (course_id, lecture_number, title, summary, summary_quality, link_kind, "
                  "key_concepts, ord, source_type) VALUES ('C8', 1, 'Structure of Modern Aircraft', "
                  "'How modern aircraft fuselage structure carries loads with stressed skins.', 'ok', 'video', '[]', 1, "
                  "'open_resource')")
        c.execute("REFRESH MATERIAL" + "IZED VIEW kb.v_material")
    lex, _, terms = fusion._lexical(_reader(material_db), fusion.content_words(
        "why are modern aircraft built with a semi-monocoque structure?"), 30)
    assert len(terms) >= 4 and "C8#1" in lex
    short, _, _ = fusion._lexical(_reader(material_db), ["modern", "zzqx"], 30)
    assert "C8#1" not in short   # a two-term question keeps strict coverage


def test_an_exact_name_beats_an_alias_match_of_the_same_type_only():
    """D117: "machine learning" tied two skills (one by alias) and a topic, and nothing was answered."""
    from orchestrator.retrieval.models import Candidate
    from orchestrator.retrieval.resolve import _decide

    def c(ref, typ, label):
        return Candidate(entity_ref=ref, entity_type=typ, label=label, score=1.0, method="exact", detail={})
    ml = [c("skill:S022", "skill", "Machine learning"),
          c("skill:ml_fundamentals", "skill", "Machine learning fundamentals and evaluation"),
          c("topic:T003", "topic", "Machine learning")]
    r = _decide("machine learning", ml, 1.0, ["skill", "topic"], set(), None, "exact")
    assert r.decision == "RESOLVED" and r.candidates[0].entity_ref == "skill:S022"
    ps = [c("course:CHE412", "course", "CHE412 Process Safety Engineering"), c("skill:sk_safety", "skill", "Process safety")]
    assert _decide("process safety", ps, 1.0, [], set(), None, "exact").decision == "AMBIGUOUS"  # across types: asked


def test_department_words_are_read_from_programme_names():
    from orchestrator.retrieval.service import Retrieval, norm_words

    class R:
        def rows(self, sql, params=(), cap=None):
            return [{"name": "B.Tech in Chemical Engineering"}, {"name": "B.S. in Statistics and Data Sciences"}], False
    ret = Retrieval.__new__(Retrieval)
    ret.reader = R()
    assert ret._dept_names() == {"chemical engineering", "statistics and data sciences"}
    assert norm_words("Chemical-Engineering ") == "chemical engineering"
