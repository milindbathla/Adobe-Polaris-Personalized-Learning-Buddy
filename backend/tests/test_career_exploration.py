"""The career exploration map (backend/app/ingest/careers.py, migration 0006, DECISIONS D24)."""
from __future__ import annotations

import hashlib
import json
import math

import psycopg
import pytest

from backend.app.ingest import careers as K

CFG = json.loads(K.CONFIG.read_text(encoding="utf-8"))
SRC = K.REPO / CFG["file"]
needs_source = pytest.mark.skipif(not SRC.exists(), reason="career exploration workbook not present")


def count(url: str, sql: str) -> int:
    with psycopg.connect(url) as c:
        return c.execute(sql).fetchone()[0]


def fake_embedder(dims: int = 256):
    """Hashed bag of words: no model, but texts sharing words land near each other."""
    calls = []

    def embed(texts):
        calls.append(len(texts))
        out = []
        for t in texts:
            v = [0.0] * dims
            for w in K._tokens(t):
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % dims] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out

    embed.calls = calls
    return embed


def config_with(tmp_path, matches: dict) -> "K.Path":
    mp = tmp_path / "career_matches.json"
    mp.write_text(json.dumps({"titles": matches}), encoding="utf-8")
    cfg = dict(CFG, matches=str(mp))
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p


# ---------------------------------------------------------------- keys and parsing (no database)
def test_signal_key_ignores_line_breaks_quotes_and_punctuation():
    a = K.signal_id("interest", "Chess\nEnjoys calculating moves")
    assert a == K.signal_id("interest", "Chess  Enjoys calculating moves") == K.signal_id("interest", "chess: enjoys "
                                                                                                   "calculating moves.")
    assert K.signal_id("por", "Students’ council head") == K.signal_id("por", "Students' council head")
    assert a != K.signal_id("ambition", "Chess Enjoys calculating moves")   # the kind is part of the key
    assert a.startswith("sig_") and len(a) == 16


def test_prepass_strips_only_unambiguous_level_words():
    assert K.prepass("Data science intern") == ("Data science", "intern")
    assert K.prepass("Junior visual designer") == ("Visual designer", "junior")
    assert K.prepass("Teaching assistant") == ("Teaching assistant", "none")   # left for the LLM to judge


@needs_source
def test_the_workbook_parses_into_signals_and_careers():
    rows = K.read_source(SRC, CFG)
    matches = json.loads((K.REPO / CFG["matches"]).read_text(encoding="utf-8"))["titles"]
    tables, rejects, summary = K.build(rows, matches)
    assert rejects == []
    assert summary["by_kind"] == {"ambition": 207, "interest": 385, "por": 263}
    assert summary["careers"] == 226 and summary["careers_with_alt_description"] == 33
    sigs = tables[K.SIGNAL.table]
    assert len({s["signal_id"] for s in sigs}) == len(sigs) == 855
    assert all("\n" not in s["text"] for s in sigs)
    careers = {c["career_id"]: c for c in tables[K.CAREER.table]}
    assert all(s["career_id"] in careers for s in sigs)
    # one description per career, sample day first; the PoR text kept aside when it differs
    alt = [c for c in careers.values() if c["extra"]]
    assert all(c["description_source"] == "career_lookup" for c in alt)
    assert all(c["description"] for c in careers.values())


# ---------------------------------------------------------------- match build step
def scripted(*answers):
    seq = list(answers)

    def complete_json(system, user, **_):
        assert "DATA\n" in user and "END DATA" in user      # titles go in the data block, not the system prompt
        return seq.pop(0)

    return complete_json


def test_llm_match_groups_level_variants_and_keeps_issued_ids():
    titles = ["Data scientist", "Data science intern", "Teaching assistant"]
    answer = {"titles": [{"title": "Data scientist", "level": "none", "base_role": "Data scientist"},
                         {"title": "Data science intern", "level": "intern", "base_role": "Data scientist"},
                         {"title": "Teaching assistant", "level": "none", "base_role": "Teaching assistant"}],
              "same_career": [["Data science intern", "Data scientist"]]}
    out = K.llm_groups(titles, scripted(answer))
    assert K.check_groups(out, titles) is None
    grouped = [g for g in out.groups if len(g.titles) == 2][0]
    assert grouped.canonical_name == "Data scientist"           # code picks the level-free title
    previous = {"Data science intern": {"career_id": "car_data_science_intern"}}
    ids = K.assign_ids(out, previous)
    assert ids["Data scientist"]["career_id"] == ids["Data science intern"]["career_id"] == "car_data_science_intern"
    assert ids["Teaching assistant"]["career_id"] == "car_teaching_assistant"


def test_llm_match_rejects_missing_or_invented_titles_twice_then_fails():
    titles = ["Data scientist", "Stage manager"]
    bad = {"titles": [{"title": "Data scientist", "level": "none", "base_role": "Data scientist"},
                      {"title": "Astronaut", "level": "none", "base_role": "Astronaut"}], "same_career": []}
    with pytest.raises(RuntimeError, match="rejected twice"):
        K.llm_groups(titles, scripted(bad, bad))
    bad_level = {"titles": [{"title": t, "level": "senior", "base_role": t} for t in titles]}
    good = {"titles": [{"title": t, "level": "none", "base_role": t} for t in titles]}
    assert len(K.llm_groups(titles, scripted(bad_level, good)).groups) == 2   # the retry recovers


# ---------------------------------------------------------------- load
@needs_source
def test_load_is_idempotent(pg, db_url):
    first = K.load(pg)
    assert first["missing"] == [] and first["run"]["status"] == "done"
    assert first["kb_rebuilt"]["partition"] == "career_exploration"
    assert count(db_url, "SELECT count(*) FROM kb.career_signal") == 855
    assert count(db_url, "SELECT count(*) FROM kb.career") == 226
    second = K.load(pg)
    r = second["run"]
    assert (r["inserted"], r["updated"], r["invalidated"]) == (0, 0, 0) and second["kb_rebuilt"] is None
    assert count(db_url, "SELECT count(*) FROM kb.career_signal_history") == 0


@needs_source
def test_dry_run_writes_nothing(pg, db_url):
    out = K.load(pg, dry_run=True)
    assert out["run"]["inserted"] == 855 + 226
    assert count(db_url, "SELECT count(*) FROM kb.career_signal") == 0


@needs_source
def test_an_unmatched_title_is_rejected_and_invalidates_nothing(pg, db_url, tmp_path):
    K.load(pg)
    matches = json.loads((K.REPO / CFG["matches"]).read_text(encoding="utf-8"))["titles"]
    matches.pop("Stage manager")
    out = K.load(pg, config=config_with(tmp_path, matches))
    r = out["run"]
    assert r["status"] == "done_with_issues" and r["rejected"] == 4
    assert all("unmatched title 'Stage manager'" in x["reason"] for x in r["rejects"])
    assert r["invalidated"] == 0
    assert count(db_url, "SELECT count(*) FROM kb.career_signal WHERE invalid_at IS NULL") == 855


@needs_source
def test_a_reload_after_an_admin_edit_is_a_conflict_not_an_overwrite(pg, db_url):
    K.load(pg)
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("UPDATE kb.career SET description = 'edited by admin', origin = 'admin' "
                  "WHERE career_id = 'car_stage_manager'")
    r = K.load(pg)["run"]
    assert r["conflicts"] == 1
    assert count(db_url, "SELECT count(*) FROM kb.career WHERE description = 'edited by admin'") == 1


@needs_source
def test_the_database_refuses_an_empty_signal_text(pg, db_url):
    K.load(pg)
    with psycopg.connect(db_url, autocommit=True) as c, pytest.raises(psycopg.errors.CheckViolation):
        c.execute("UPDATE kb.career_signal SET text = '  ' WHERE ord = 0")


# ---------------------------------------------------------------- embeddings and search
@needs_source
def test_embedding_pass_is_incremental_and_follows_text_edits(pg, db_url):
    K.load(pg)
    emb = fake_embedder()
    first = K.embed_pending(pg, emb, "fake/bow", batch=200)
    assert first["embedded"] == 855 + 226 and first["pending"] == 0 and first["error"] is None
    assert K.embed_pending(pg, emb, "fake/bow")["embedded"] == 0          # nothing changed, no calls
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("UPDATE kb.career_signal SET text = text || ' and plays blitz' WHERE ord = 0")
    assert K.embedding_status(pg, "fake/bow")["pending"] == 1
    assert K.embed_pending(pg, emb, "fake/bow")["embedded"] == 1
    # a second model sits beside the first instead of replacing it
    assert K.embedding_status(pg, "fake/other")["pending"] == 855 + 226
    # embeddings never version a source row
    assert count(db_url, "SELECT count(*) FROM kb.career_history") == 0


@needs_source
def test_a_failing_embedder_leaves_rows_pending_and_load_unaffected(pg):
    K.load(pg)

    def down(texts):
        raise RuntimeError("provider unreachable")

    out = K.embed_pending(pg, down, "fake/bow")
    assert out["embedded"] == 0 and out["pending"] == 855 + 226 and "unreachable" in out["error"]


@needs_source
def test_search_ranks_by_similarity_and_falls_back_to_lexical(pg):
    K.load(pg)
    emb = fake_embedder()
    K.embed_pending(pg, emb, "fake/bow", batch=500)
    q = "I love chess, calculating candidate moves against the clock"
    by_vec = K.search(pg, q, embedder=emb, model="fake/bow")
    assert by_vec["method"] == "embedding"
    assert by_vec["careers"][0]["career_id"] == "car_quantitative_research_intern"
    assert by_vec["careers"][0]["why"][0]["kind"] == "interest"
    lexical = K.search(pg, q)                                          # no embedder: offline fallback
    assert lexical["method"] == "lexical"
    assert lexical["careers"][0]["career_id"] == "car_quantitative_research_intern"
    amb = K.search(pg, "want to work on water supply and drainage", kinds={"ambition"})
    assert all(h["kind"] == "ambition" for c in amb["careers"] for h in c["why"])
    assert amb["careers"][0]["career_id"] == "car_water_and_wastewater_engineer_trainee"


def test_a_local_ollama_model_gets_no_api_key_and_its_role_prefix(monkeypatch):
    import litellm

    seen = []

    def fake(model, input, **kw):
        seen.append((model, input, kw))
        return type("R", (), {"data": [{"embedding": [1.0, 0.0]} for _ in input]})()

    monkeypatch.setattr(litellm, "embedding", fake)
    monkeypatch.setenv("LLM_API_KEYS", "not-for-ollama")
    monkeypatch.delenv("OLLAMA_API_BASE", raising=False)
    K.litellm_embedder("ollama/nomic-embed-text")(["Chess"])
    K.litellm_embedder("ollama/nomic-embed-text", role="query")(["I like chess"])
    (_, docs, kw), (_, query, _) = seen
    assert docs == ["search_document: Chess"] and query == ["search_query: I like chess"]
    assert "api_key" not in kw and kw["api_base"] == "http://localhost:11434"
