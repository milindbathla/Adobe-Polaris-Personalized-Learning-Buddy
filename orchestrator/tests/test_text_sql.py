"""Text-to-SQL (orchestrator/retrieval/text_sql.py): the checker without a database, the scoping with one.

The database tests need migration 0042 applied and DATABASE_URL set; they are skipped otherwise.
"""
from __future__ import annotations

import os

import pytest

from orchestrator.retrieval.text_sql import SQLRefused, check_sql, facts, views_read

ALLOWED = {"kb.v_course_card", "kb.v_semester_course", "kb.v_skill", "student.my_profile", "student.my_course_record"}


@pytest.mark.parametrize("sql", [
    "SELECT code, title FROM kb.v_semester_course WHERE programme_id = 'BTECH_CHE' AND semester = 6",
    "SELECT code FROM kb.v_course_card WHERE title ILIKE '%heat%';",
    "WITH x AS (SELECT code FROM kb.v_course_card) SELECT code FROM x UNION SELECT code FROM student.my_course_record",
    "SELECT c.code, e->>'code' FROM kb.v_course_card c, jsonb_array_elements(c.prereq_edges) e",
    "SELECT status, count(*) FROM student.my_course_record GROUP BY status",
])
def test_plain_reads_pass(sql):
    assert check_sql(sql, ALLOWED)


@pytest.mark.parametrize("sql, why", [
    ("", "empty"),
    ("DELETE FROM kb.course", "only a SELECT"),
    ("UPDATE kb.v_skill SET name = 'x'", "only a SELECT"),
    ("SELECT 1; SELECT 2", "exactly one"),
    ("SELECT * FROM kb.v_skill; DROP TABLE kb.course", "exactly one"),
    ("WITH d AS (DELETE FROM kb.course RETURNING *) SELECT * FROM d", "DELETE"),
    ("SELECT * INTO kb.copy FROM kb.v_skill", "INTO"),
    ("SELECT * FROM kb.v_skill FOR UPDATE", "LOCK"),
    ("SELECT * FROM kb.course", "not a view you may read"),
    ("SELECT * FROM student.v_profile", "not a view you may read"),        # every student's rows
    ("SELECT * FROM student.student", "not a view you may read"),
    ("SELECT * FROM my_profile", "name the schema"),
    ("SELECT * FROM pg_catalog.pg_authid", "not a view you may read"),
    ("SELECT set_config('app.student_id', 'S0001', true)", "set_config"),  # reading another student
    ("SELECT current_setting('app.student_id')", "current_setting"),
    ("SELECT pg_sleep(10)", "pg_sleep"),
    ("SELECT pg_read_file('/etc/passwd')", "pg_read_file"),
    ("SELECT query_to_xml('select 1', true, true, '')", "query_to_xml"),
    ("SELECT lo_import('/tmp/x')", "lo_import"),
    ("SELEC code FROM kb.v_skill", "does not parse"),
])
def test_anything_but_a_plain_read_is_refused(sql, why):
    with pytest.raises(SQLRefused, match=why):
        check_sql(sql, ALLOWED)


def test_rows_become_fact_lines_with_their_source():
    rows = [{"code": "CHE212", "title": "HEAT TRANSFER", "credits": 9, "note": None}]
    f = facts(["code", "title", "credits", "note"], rows, ["kb.v_course_card"])
    assert f[0]["text"] == "code: CHE212; title: HEAT TRANSFER; credits: 9; note: (empty)"  # asked for, so said
    assert f[0]["ref"] == "CHE212" and f[0]["source"] == "kb.v_course_card"
    assert views_read("SELECT a.code FROM kb.v_course_card a JOIN kb.v_skill s ON true") == \
        ["kb.v_course_card", "kb.v_skill"]


# ------------------------------------------------------------------ against the database

def _reader():
    if not os.getenv("DATABASE_URL"):
        pytest.skip("no DATABASE_URL")
    from orchestrator.retrieval.db import KBReader
    r = KBReader(os.environ["DATABASE_URL"])
    try:
        with r._lock:
            ok = r.conn().execute("SELECT 1 FROM pg_roles WHERE rolname = 'kb_sql'").fetchone()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"database not reachable: {e}")
    if not ok:
        pytest.skip("migration 0042 not applied")
    return r


def _two_students(r):
    import psycopg  # the owner login: the reader itself may not list students, which is the point
    with psycopg.connect(r.url) as c:
        got = c.execute("SELECT student_id FROM student.v_profile ORDER BY student_id LIMIT 2").fetchall()
    if len(got) < 2:
        pytest.skip("needs two students")
    return [g[0] for g in got]


def test_my_views_show_only_the_session_student():
    r = _reader()
    a, b = _two_students(r)
    _, rows, _ = r.scoped_rows("SELECT DISTINCT student_id FROM student.my_profile", a)
    assert [x["student_id"] for x in rows] == [a]
    _, rows, _ = r.scoped_rows("SELECT DISTINCT student_id FROM student.my_profile", b)
    assert [x["student_id"] for x in rows] == [b]
    # a condition of the query cannot widen the filter (security_barrier)
    _, rows, _ = r.scoped_rows(f"SELECT student_id FROM student.my_profile WHERE student_id = '{b}' OR true", a)
    assert {x["student_id"] for x in rows} <= {a}


def test_the_database_refuses_what_the_checker_might_miss():
    import psycopg
    r = _reader()
    a, _ = _two_students(r)
    for sql in ("SELECT count(*) FROM student.v_profile", "SELECT count(*) FROM kb.course",
                "DELETE FROM kb.course WHERE false"):
        with pytest.raises(psycopg.Error):
            r.scoped_rows(sql, a)
    # the role and the student setting end with the query: the reader is kb_reader again
    with r._lock:
        c = r.conn()
        assert c.execute("SELECT current_user AS u").fetchone()["u"] == "kb_reader"
        assert c.execute("SELECT current_setting('app.student_id', true) AS s").fetchone()["s"] in (None, "")


def _search(with_meaning: bool):
    from orchestrator.retrieval import hybrid
    from orchestrator.retrieval.text_sql import Search
    r = _reader()
    if not with_meaning:
        hybrid.configure(None)
        return Search(r, None)
    from orchestrator.retrieval.service import embedder_from_env
    emb, model = embedder_from_env()
    if not emb:
        pytest.skip("no embedder configured")
    hybrid.configure(hybrid.Hybrid(hybrid.QueryEmbedder(emb, model), None))
    return Search(r, model)


def test_search_finds_by_words_without_an_embedder():
    got = _search(False).find("heat transfer", "course", 5)
    assert not got["meaning_search"]
    assert got["matches"][0]["id"] == "CHE212" and got["join_on"] == "kb.v_course_card.code"


def test_search_by_meaning_ranks_the_subject_first():
    s = _search(True)
    try:
        got = s.find("data structures and algorithms", "resource", 6)
    except Exception as e:  # noqa: BLE001  the provider is down or out of credit: not this code's fault
        pytest.skip(f"embedding call failed: {type(e).__name__}")
    if not got["meaning_search"]:
        pytest.skip("embedding unavailable")
    assert all("data structure" in m["name"].lower() or "algorithm" in m["name"].lower() for m in got["matches"][:3])
    ml = s.find("machine learning", "course", 6)["matches"]
    assert {"CS771", "CHE657"} <= {m["id"] for m in ml}


def test_search_refuses_an_unknown_kind():
    with pytest.raises(SQLRefused, match="unknown kind"):
        _search(False).find("x y", "faculty")


def test_rows_are_capped():
    r = _reader()
    a, _ = _two_students(r)
    _, rows, more = r.scoped_rows("SELECT code FROM kb.v_semester_course", a)
    assert len(rows) <= 300 and more


def test_search_results_become_a_matches_table_the_query_can_join():
    from orchestrator.retrieval.text_sql import with_matches
    m = [{"id": "CS771", "name": "Intro to ML", "score": 0.9}, {"id": "x'); DROP TABLE kb.course; --", "name": "n", "score": 0.5}]
    q = with_matches("WITH a AS (SELECT * FROM matches) SELECT c.code FROM kb.v_course_card c JOIN a ON a.id = c.code", m)
    assert q.startswith("WITH matches AS")                       # first, so the model's own WITH parts can read it
    assert "'x''); DROP TABLE kb.course; --'" in q                # a name stays a string
    assert check_sql(q, ALLOWED)                                  # and the whole query still passes the check
    empty = with_matches("SELECT id FROM matches", [])
    assert "WHERE FALSE" in empty.upper() and check_sql(empty, ALLOWED)
    with pytest.raises(SQLRefused):
        with_matches("DELETE FROM kb.course", m)
