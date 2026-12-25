"""Retrieval views and the read-only role (migration 0007, build plan slice R0)."""
from __future__ import annotations

import psycopg
import pytest

from orchestrator.retrieval.db import KBReader

VIEWS = ["kb.v_course_card", "kb.v_skill", "kb.v_course_skill", "kb.v_topic", "kb.v_goal", "kb.v_goal_path",
         "kb.v_role_track", "kb.v_track_insight", "kb.v_practice_item", "kb.v_resource", "kb.v_opportunity", "kb.v_career", "kb.v_career_signal",
         "student.v_profile", "student.v_course_record", "student.v_mastery", "student.v_active_goal"]


@pytest.fixture(scope="module")
def full_db(pg_databases):
    """Every seed loaded once (the same code as ``make reset``); the tests only read."""
    from backend.app.db.reset import reset

    url = pg_databases.new()
    reset(url)
    yield url
    pg_databases.drop(url)


def test_every_view_has_rows_on_the_full_seed(full_db):
    r = KBReader(full_db)
    try:
        empty = [v for v in VIEWS if r.rows(f"SELECT 1 FROM {v} LIMIT 1")[0] == []]
    finally:
        r.close()
    assert empty == []


def test_every_view_is_empty_not_an_error_before_any_ingest(db_url):
    """A partial or empty database renders as empty states (CLAUDE.md 9.1), never an error."""
    r = KBReader(db_url)
    try:
        assert all(r.rows(f"SELECT count(*) AS n FROM {v}")[0][0]["n"] == 0 for v in VIEWS)
    finally:
        r.close()


def test_catalogue_facts_win_and_engine_only_courses_stay_answerable(full_db):
    r = KBReader(full_db)
    try:
        rows = {x["code"]: x for x in r.rows("SELECT * FROM kb.v_course_card WHERE code = ANY(%s)",
                                             (["CHE221", "CHE326"],))[0]}
    finally:
        r.close()
    # R-D2: CHE221 exists in both; the catalogue title and credits win, the engine adds the offering terms
    assert rows["CHE221"]["in_catalogue"] and rows["CHE221"]["in_engine_kb"]
    assert rows["CHE221"]["title"] != rows["CHE221"]["engine_title"]
    assert rows["CHE221"]["offered_in"] == ["ODD"]
    # CHE326 is only in the placeholder engine KB
    assert not rows["CHE326"]["in_catalogue"] and rows["CHE326"]["in_engine_kb"]


def test_the_reader_cannot_write_or_read_base_tables(full_db):
    r = KBReader(full_db)
    try:
        for stmt in ["INSERT INTO kb.entity_search (entity_ref, entity_type, label, search_text, tsv) "
                     "VALUES ('x', 'x', 'x', 'x', ''::tsvector)",
                     "UPDATE kb.career SET name = 'x'",
                     "DELETE FROM kb.career_signal",
                     "SELECT 1 FROM kb.catalogue_course LIMIT 1",
                     "SELECT 1 FROM student.engine_doc LIMIT 1"]:
            with pytest.raises(psycopg.Error):
                r.rows(stmt)
    finally:
        r.close()


def test_a_slow_statement_is_cancelled(db_url):
    r = KBReader(db_url)
    try:
        with pytest.raises(psycopg.errors.QueryCanceled):
            r.rows("SELECT pg_sleep(5)")  # past db.statement_timeout_ms (3000, D142)
    finally:
        r.close()


def test_the_row_cap_truncates_and_says_so(full_db):
    r = KBReader(full_db)
    try:
        rows, truncated = r.rows("SELECT code FROM kb.v_course_card ORDER BY code", cap=5)
    finally:
        r.close()
    assert len(rows) == 5 and truncated
