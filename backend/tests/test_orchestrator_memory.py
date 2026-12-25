"""The orchestrator's memory on Postgres (orchestrator/memory/pg_files.py, migration 0016, decisions D34 and D37):
one row per record, the same interface as the JSON files, forget erases the words, the change-event log is not
persisted. The whole orchestrator suite also runs on it with ``make test-orch-pg``."""
from __future__ import annotations

import psycopg
import pytest

from orchestrator.contracts.schemas import AuditRecord, PersonaEntry, Provenance
from orchestrator.memory.pg_files import PgStudentFiles, UnknownStudentError
from orchestrator.memory.stores import AuditLog, Capabilities, EventBus, PersonaStore, StateStore, TurnStore

SID = "S1024"  # in the shared record after the ``seeded`` fixture


def q(url: str, sql: str, args=()):
    with psycopg.connect(url) as c:
        return c.execute(sql, args).fetchall()


@pytest.fixture
def files(seeded):
    f = PgStudentFiles(seeded.conninfo)
    yield f
    f.close()


def entry(text: str) -> PersonaEntry:
    return PersonaEntry(student_id=SID, kind="PREFERENCE", text=text, confidence=0.8, status="ACTIVE",
                        provenance=Provenance(source="PANEL"))


def test_one_row_per_record_in_order_and_round_trip(files, seeded):
    docs = [{"turn_id": f"t{i}", "role": "student", "text": f"hello {i}", "session_id": "s1", "at": "2027-02-15"}
            for i in range(3)]
    files.save(SID, "turns.json", {"turns": docs})
    rows = q(seeded.conninfo, "SELECT turn_id, ord, role, text FROM orchestrator.turn WHERE student_id = %s "
                              "ORDER BY ord", (SID,))
    assert rows == [("t0", 0, "student", "hello 0"), ("t1", 1, "student", "hello 1"), ("t2", 2, "student", "hello 2")]
    assert files.load(SID, "turns.json", {"turns": []})["turns"] == docs


def test_a_save_touches_only_changed_rows_and_drops_missing_ones(files, seeded):
    a, b = {"turn_id": "a", "text": "x"}, {"turn_id": "b", "text": "y"}
    files.save(SID, "turns.json", {"turns": [a, b]})
    before = dict(q(seeded.conninfo, "SELECT turn_id, updated_at FROM orchestrator.turn WHERE student_id = %s", (SID,)))
    files.save(SID, "turns.json", {"turns": [a, {**b, "text": "changed"}]})
    after = dict(q(seeded.conninfo, "SELECT turn_id, updated_at FROM orchestrator.turn WHERE student_id = %s", (SID,)))
    assert after["a"] == before["a"] and after["b"] > before["b"]
    files.save(SID, "turns.json", {"turns": [a]})
    assert [r[0] for r in q(seeded.conninfo, "SELECT turn_id FROM orchestrator.turn WHERE student_id = %s", (SID,))] \
        == ["a"]


def test_the_stores_run_unchanged_on_postgres(files):
    caps = Capabilities()
    tok = caps.mint("kernel", SID, expires_in_s=60, writes=100)
    persona = PersonaStore(files, caps)
    e = persona.kernel_upsert(tok, entry("I study best in the morning"))
    assert [x.text for x in persona.all(SID)] == ["I study best in the morning"]
    persona.set_status(tok, SID, e.entry_id, "SUPERSEDED")
    assert persona.get(SID, e.entry_id).status == "SUPERSEDED"  # the cache saw the write
    st = StateStore(files)
    st.update(SID, lambda d: d["pins"].append({"course_code": "CHE221"}))
    assert StateStore(files).load(SID)["pins"] == [{"course_code": "CHE221"}]
    turns = TurnStore(files)
    turns.add(SID, {"turn_id": "t1", "role": "student", "text": "hi"})
    assert turns.get(SID, "t1")["text"] == "hi"


def test_forget_erases_the_words_with_no_history_copy(files, seeded):
    caps = Capabilities()
    tok = caps.mint("kernel", SID, expires_in_s=60, writes=100)
    persona = PersonaStore(files, caps)
    e = persona.kernel_upsert(tok, entry("my secret plan"))
    persona.retract(tok, SID, e.entry_id)
    dump = str(q(seeded.conninfo, "SELECT doc, text FROM orchestrator.persona_entry WHERE student_id = %s", (SID,)))
    assert "my secret plan" not in dump
    hist = q(seeded.conninfo, "SELECT table_name FROM information_schema.tables WHERE table_schema = 'orchestrator' "
                              "AND table_name LIKE '%%_history'")
    assert hist == []
    persona.wipe(caps.mint("kernel", SID, expires_in_s=60, writes=10), SID)
    assert q(seeded.conninfo, "SELECT count(*) FROM orchestrator.persona_entry WHERE student_id = %s", (SID,)) == [(0,)]


def test_audit_is_append_only_rows(files, seeded):
    log = AuditLog(files)
    r = log.write(AuditRecord(student_id=SID, actor="KERNEL", outcome="ANSWERED"))
    log.write(r)  # idempotent on audit_id
    assert [x.audit_id for x in log.rows(SID)] == [r.audit_id]
    assert q(seeded.conninfo, "SELECT actor, outcome FROM orchestrator.audit WHERE student_id = %s", (SID,)) == \
        [("KERNEL", "ANSWERED")]
    with pytest.raises(PermissionError):
        files.delete(SID, "audit.jsonl")


def test_change_events_are_not_persisted(files, seeded):
    bus = EventBus(files)
    from orchestrator.contracts.schemas import ChangeEvent
    bus.publish(ChangeEvent(event_type="memory.changed", student_id=SID, session_id="s1", payload={"x": 1}))
    assert len(bus.history(SID)) == 1
    files.save(SID, "events.jsonl", {"anything": True})  # a no-op by design (D37)
    tables = {r[0] for r in q(seeded.conninfo, "SELECT table_name FROM information_schema.tables "
                                               "WHERE table_schema = 'orchestrator'")}
    assert not any("event" in t for t in tables)
    bus.clear(SID)
    assert bus.history(SID) == []


def test_memory_only_for_a_student_of_the_shared_record(files):
    with pytest.raises(UnknownStudentError):
        files.save("S_NOBODY", "turns.json", {"turns": [{"turn_id": "t", "text": "x"}]})
    with pytest.raises(ValueError):
        files.load("bad id!", "turns.json", {})
