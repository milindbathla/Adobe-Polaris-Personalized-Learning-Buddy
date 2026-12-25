"""Search over memory. Facts the student told the buddy are in mem0 on pgvector (D111): its search finds a fact by
meaning and by words, scoped to one student, and forgetting deletes it. Episodes keep the hybrid search of D84
(migration 0030). A fake embedder stands in for the model, so nothing leaves the machine."""
from __future__ import annotations

import psycopg
import pytest

from orchestrator.contracts.schemas import EpisodeRecord, SemanticFact
from orchestrator.memory.pg_files import PgStudentFiles
from orchestrator.memory.stores import Capabilities, EpisodeStore
from orchestrator.personalization.memory import COLLECTION, StudentMemory
from orchestrator.retrieval import hybrid

SID = "S1024"
MODEL = "test/fake-embed"

# three directions: "night" texts, "morning" texts, everything else
def fake_embed(texts: list[str]) -> list[list[float]]:
    out = []
    for t in texts:
        t = t.lower()
        out.append([1.0 if any(w in t for w in ("night", "late", "owl")) else 0.0,
                    1.0 if any(w in t for w in ("morning", "early", "dawn")) else 0.0, 0.1])
    return out


def vectors(url: str, kind: str) -> dict[str, str]:
    with psycopg.connect(url) as c:
        return dict(c.execute("SELECT owner_id, text_hash FROM orchestrator.memory_embedding "
                              "WHERE student_id = %s AND owner_kind = %s", (SID, kind)).fetchall())


@pytest.fixture
def files(seeded):
    f = PgStudentFiles(seeded.conninfo)
    yield f
    f.close()


@pytest.fixture
def on():
    hybrid.configure(hybrid.Hybrid(hybrid.QueryEmbedder(fake_embed, MODEL), None))
    yield
    hybrid.configure(None)


def fact(text: str) -> SemanticFact:
    return SemanticFact(student_id=SID, kind="PREFERENCE", text=text, quote=text)


def test_mem0_finds_a_fact_by_meaning_keeps_students_apart_and_forgets(seeded, tmp_path):
    caps = Capabilities()
    tok = caps.mint("kernel", SID, expires_in_s=60, writes=100)
    other = caps.mint("kernel", "S2048", expires_in_s=60, writes=100)
    mem = StudentMemory(caps, None, fake_embed, data_dir=tmp_path, database_url=seeded.conninfo)
    a = mem.add(tok, fact("I study late at night"))
    b = mem.add(tok, fact("Gym before class"))
    mem.add(other, fact("I study late at night").model_copy(update={"student_id": "S2048"}))
    with psycopg.connect(seeded.conninfo) as c:  # in our database, in schema orchestrator
        assert c.execute(f"SELECT count(*) FROM orchestrator.{COLLECTION}").fetchone()[0] == 3

    # meaning finds it although no word is shared ("owl" vs "late at night"); the other student's copy never shows
    hits = mem.search(SID, "am I a night owl person", k=2, min_score=0.5)
    assert [f.fact_id for f, _ in hits] == [a.fact_id]

    mem.invalidate(tok, SID, b.fact_id, "SUPERSEDED")  # kept, marked: no longer found
    assert [f.fact_id for f in mem.valid(SID)] == [a.fact_id] and len(mem.all(SID)) == 2
    assert mem.restore(tok, SID, b.fact_id) and len(mem.valid(SID)) == 2

    mem.invalidate(tok, SID, a.fact_id, "RETRACTED")  # forgetting deletes
    assert [f.fact_id for f in mem.all(SID)] == [b.fact_id]
    assert mem.wipe(SID) == 1 and mem.all(SID) == [] and len(mem.all("S2048")) == 1


def test_episode_is_embedded_on_save_once_and_dropped_on_delete(files, seeded, on):
    calls: list[list[str]] = []

    def counting(texts: list[str]) -> list[list[float]]:
        calls.append(texts)
        return fake_embed(texts)

    eps = EpisodeStore(files, embed=counting, model=MODEL)
    ep = EpisodeRecord(episode_id="ep1", student_id=SID, session_id="s1", start="2027-02-01T10:00:00+05:30",
                       end="2027-02-01T11:00:00+05:30", summary="Planned early morning revision before quizzes")
    other = EpisodeRecord(episode_id="ep2", student_id=SID, session_id="s2", start="2027-02-02T10:00:00+05:30",
                          end="2027-02-02T11:00:00+05:30", summary="Talked about the CHE221 midsem score")
    eps.save(ep)
    eps.save(other)
    assert set(vectors(seeded.conninfo, "episode")) == {"ep1", "ep2"}
    n = len(calls)
    eps.save(ep)  # unchanged text: no second provider call
    assert len(calls) == n

    # "dawn study" shares no word with ep1's summary; its vector does
    assert eps.recall(SID, text="when do I do dawn study", k=1)[0].episode_id == "ep1"
    # an exact course code still wins by words
    assert eps.recall(SID, text="CHE221 midsem", k=1)[0].episode_id == "ep2"

    eps.delete(SID, "ep1")
    assert set(vectors(seeded.conninfo, "episode")) == {"ep2"}
    eps.wipe(SID)
    assert vectors(seeded.conninfo, "episode") == {}


def test_fuse_keeps_every_lexical_hit_and_adds_vector_hits():
    lex = {"a": 0.9, "b": 0.1, "c": 0.0}
    cos = {"a": 0.2, "b": 0.3, "c": 0.8}
    ranked = dict(hybrid.fuse(lex, cos, 0.25, 0.5))
    assert set(ranked) == {"a", "c"}  # b clears neither floor
    assert ranked["a"] == 0.9 and 0.25 <= ranked["c"] <= 1.0
    assert hybrid.too_short("entropy") and not hybrid.too_short("entropy problems")
