"""S0.1: the engine KB and the recommender's student state in Postgres (CLAUDE.md sections 3 and 9.2)."""
from __future__ import annotations

import json

import psycopg
import pytest

from backend.app.seed import recommender as L
from recommendation_system.src.pg_store import KB_ENTITIES, PROGRAMME, PgStore
from recommendation_system.src.service import RecommendationService
from recommendation_system.src.storage import DEFAULT_KB_ROOT, DEFAULT_STUDENTS_DIR, JSONStore

NOW = "2027-02-15T08:00:00+05:30"


def dump(m) -> str:
    return json.dumps(m.model_dump(mode="json"), sort_keys=True)


def sql(url: str, q: str, args=()):
    with psycopg.connect(url, autocommit=True) as c:
        cur = c.execute(q, args)
        return cur.fetchall() if cur.description else None


@pytest.fixture
def json_store():
    return JSONStore(DEFAULT_KB_ROOT, DEFAULT_STUDENTS_DIR)


# ---------------------------------------------------------------- schema
def test_every_model_field_has_a_column_and_history_mirrors_live_tables(db_url):
    """The Python mapping and the migration agree, and each history table has every live column."""
    for ent in [e for e, _, _ in KB_ENTITIES] + [PROGRAMME]:
        sch, name = ent.table.split(".")
        cols = {r[0] for r in sql(db_url, "SELECT column_name FROM information_schema.columns WHERE "
                                          "table_schema = %s AND table_name = %s", (sch, name))}
        missing = (set(ent.columns) | {ent.key, "extra", "ord", "origin", "invalid_at", "version"}) - cols
        assert not missing, f"{ent.table} lacks {missing}"
    rows = sql(db_url, """SELECT l.table_schema || '.' || l.table_name, l.column_name FROM information_schema.columns l
                          WHERE l.table_schema IN ('kb', 'student') AND l.table_name NOT LIKE '%%_history'
                            AND EXISTS (SELECT 1 FROM information_schema.tables b   -- views have no history
                                        WHERE b.table_schema = l.table_schema AND b.table_name = l.table_name
                                          AND b.table_type = 'BASE TABLE')
                            AND NOT EXISTS (SELECT 1 FROM information_schema.columns h
                                            WHERE h.table_schema = l.table_schema
                                              AND h.table_name = l.table_name || '_history'
                                              AND h.column_name = l.column_name)""")
    # recomputable caches with no history by design (DECISIONS D24): a vector is re-derived, never edited
    no_history = {"kb.career_embedding", "kb.entity_search", "kb.entity_embedding",  # + the retrieval index (0007)
                  "kb.faculty_embedding",                                           # research map vectors (D26)
                  "kb.nptel_embedding",                                             # NPTEL vectors (D29)
                  "kb.nptel_topic_link", "kb.nptel_course_topic",                   # derived NPTEL links (D30, D32)
                  "kb.nptel_lecture_skill",                                         # derived lecture skills (D51)
                  "kb.concept", "kb.concept_neighbor", "kb.concept_lexeme",         # onboarding similarity index (D38)
                  "kb.text_embedding", "kb.concept_link",                           # derived, recomputed (0030, 0031)
                  "student.metric_event", "student.workbook_audit"}                 # append-only logs (0032, 0026)
    assert [r for r in rows if r[0] not in no_history] == []


# ---------------------------------------------------------------- parity with the JSON store
def test_kb_and_student_read_back_identical_to_json(seeded, json_store):
    kj, kp = json_store.load_kb(), seeded.load_kb()
    # the sample KB has only ``programme``; Postgres also lists it under ``programmes``
    assert kj.structure.programmes == [] and kp.structure.programmes == [kj.structure.programme]
    kp.structure.programmes = []
    for part in ("structure", "competency", "content", "rules"):
        assert dump(getattr(kj, part)) == dump(getattr(kp, part)), part
    sj, sp = json_store.load_inputs("S1024"), seeded.load_inputs("S1024")
    for part in ("profile", "goals", "mastery", "preferences", "plans"):
        assert dump(getattr(sj, part)) == dump(getattr(sp, part)), part
    assert json.dumps(sj.calendar, sort_keys=True) == json.dumps(sp.calendar, sort_keys=True)
    assert seeded.list_students() == ["S1024", "S2001", "S2002", "S2003", "S2004", "S2005"]


def test_replan_on_postgres_gives_the_same_plan_as_on_json(seeded, tmp_path):
    import shutil

    shutil.copytree(DEFAULT_KB_ROOT, tmp_path / "d")
    shutil.copytree(DEFAULT_STUDENTS_DIR, tmp_path / "d" / "students")
    a = RecommendationService(str(tmp_path / "d")).replan("S1024", "initial", now=NOW)
    b = RecommendationService(store=seeded).replan("S1024", "initial", now=NOW)
    assert json.dumps(a["plan"], sort_keys=True) == json.dumps(b["plan"], sort_keys=True)
    assert a["validation"] == b["validation"]
    # the committed plan is in Postgres, readable by a fresh store
    again = PgStore(seeded.conninfo)
    try:
        assert again.load_student("S1024").plans.current_plan_version == b["plan_version"]
    finally:
        again.close()


# ---------------------------------------------------------------- ingestion
def test_loading_the_same_seeds_twice_changes_nothing(pg):
    first_kb, first_st = L.load_kb(pg), L.load_students(pg)
    assert first_kb["inserted"] > 100 and first_st["inserted"] > 0 and not first_st["rejects"]
    kb, st = L.load_kb(pg), L.load_students(pg)
    for r in (kb, st):
        assert (r["inserted"], r["updated"], r["invalidated"], r["conflicts"]) == (0, 0, 0, 0)
        assert r["status"] == "done"
    runs = sql(pg.conninfo, "SELECT entity, status, file_hash IS NOT NULL FROM ingest.ingest_run ORDER BY id")
    assert runs == [("kb", "done", True), ("student", "done", True)] * 2


def test_dry_run_counts_but_writes_nothing(pg):
    r = L.load_kb(pg, dry_run=True)
    assert r["inserted"] > 100
    assert sql(pg.conninfo, "SELECT count(*) FROM kb.course")[0][0] == 0
    assert sql(pg.conninfo, "SELECT dry_run FROM ingest.ingest_run")[0][0] is True


def test_a_row_missing_from_the_source_is_invalidated_not_deleted_and_can_return(seeded):
    kb = seeded.load_kb()
    gone = kb.structure.courses.pop()
    c = seeded.write_kb(kb)
    assert c.by_table["kb.course"]["invalidated"] == 1
    assert gone.code not in {x.code for x in seeded.load_kb().structure.courses}
    assert sql(seeded.conninfo, "SELECT invalid_at IS NOT NULL FROM kb.course WHERE code = %s", (gone.code,)) == [(True,)]
    kb.structure.courses.append(gone)
    assert seeded.write_kb(kb).by_table["kb.course"]["updated"] == 1
    assert gone.code in {x.code for x in seeded.load_kb().structure.courses}


def test_an_admin_edit_survives_a_reload_as_a_conflict(seeded):
    sql(seeded.conninfo, "UPDATE kb.course SET credits = credits + 1, origin = 'adminer' WHERE code = 'CHE211'")
    edited = sql(seeded.conninfo, "SELECT credits FROM kb.course WHERE code = 'CHE211'")[0][0]
    r = L.load_kb(seeded)
    assert r["conflicts"] == 1 and r["status"] == "done_with_issues"
    assert sql(seeded.conninfo, "SELECT credits FROM kb.course WHERE code = 'CHE211'")[0][0] == edited


# ---------------------------------------------------------------- history and engine writes
def test_raw_update_keeps_the_old_version_in_history(seeded):
    sql(seeded.conninfo, "UPDATE kb.course SET title = 'Renamed' WHERE code = 'CHE211'")
    live = sql(seeded.conninfo, "SELECT version, title FROM kb.course WHERE code = 'CHE211'")[0]
    hist = sql(seeded.conninfo, "SELECT version, title FROM kb.course_history WHERE code = 'CHE211'")
    assert live == (2, "Renamed") and len(hist) == 1 and hist[0][0] == 1 and hist[0][1] != "Renamed"
    assert any(c.title == "Renamed" for c in seeded.load_kb().structure.courses)


def test_engine_saves_version_the_document_and_skip_unchanged(seeded):
    svc = RecommendationService(store=seeded)
    q = ("SELECT version FROM student.engine_doc WHERE student_id = 'S1024' AND part = 'preferences'")
    v0 = sql(seeded.conninfo, q)[0][0]
    svc.update_preferences("S1024", {"hours_per_week": 9}, now=NOW, replan=False)
    svc.update_preferences("S1024", {"hours_per_week": 9}, now=NOW, replan=False)  # same again: no new version
    assert seeded.load_student("S1024").preferences.hours_per_week == 9
    assert sql(seeded.conninfo, q)[0][0] == v0 + 1
    hist = sql(seeded.conninfo, "SELECT count(*) FROM student.engine_doc_history WHERE student_id = 'S1024' AND "
                                "part = 'preferences'")[0][0]
    assert hist == v0


def test_grades_are_rows_and_close_term_moves_registrations_to_results(seeded):
    sid = "S2001"
    st = seeded.load_student(sid)
    current = st.profile.current_courses
    assert current, "the seed overlay registers S2001 in courses this term"
    rows = sql(seeded.conninfo, "SELECT code FROM student.course_record WHERE student_id = %s AND status = 'current' "
                                "AND invalid_at IS NULL ORDER BY ord", (sid,))
    assert [r[0] for r in rows] == current
    svc = RecommendationService(store=seeded)
    res = svc.update_record(sid, completed=[{"code": c, "grade": "B", "term": st.profile.current_term}
                                            for c in current], close_term=True, now="2027-05-15T10:00:00+05:30",
                            replan=False)
    assert res.get("term_rollover")
    after = seeded.load_student(sid).profile
    assert after.current_courses == [] and set(current) <= after.completed_codes
    stale = sql(seeded.conninfo, "SELECT count(*) FROM student.course_record WHERE student_id = %s AND status = "
                                 "'current' AND invalid_at IS NOT NULL", (sid,))[0][0]
    assert stale == len(current)  # registrations are invalidated, never deleted


def test_a_grade_edited_in_the_database_reaches_the_engine(seeded):
    sql(seeded.conninfo, "UPDATE student.course_record SET grade = 'A*' WHERE student_id = 'S1024' AND "
                         "status = 'completed' AND ord = 0")
    p = PgStore(seeded.conninfo)
    try:
        assert p.load_student("S1024").profile.completed_courses[0].grade == "A*"
    finally:
        p.close()


def test_overlay_writes_never_reach_postgres(seeded):
    before = dump(seeded.load_student("S1024").plans)
    svc = RecommendationService(store=seeded.overlay())
    out = svc.replan("S1024", "initial", now=NOW)
    assert out["plan_version"] >= 1
    assert svc.store.load_student("S1024").plans.current_plan_version == out["plan_version"]
    assert dump(seeded.load_student("S1024").plans) == before


def test_service_uses_postgres_when_database_url_is_set(seeded, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", seeded.conninfo)
    svc = RecommendationService()
    try:
        assert svc.list_students()["students"][0] == "S1024"
        assert type(svc.store).__name__ == "PgStore"
    finally:
        svc.store.close()
