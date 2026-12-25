"""Tests for `db_access`: verifying that inserts, updates (plus their `*_history` rows), and deletes on the source
database are copied accurately into the target local database, and that a second run makes zero changes.
"""
from __future__ import annotations

import psycopg
import pytest

# db_access (the Supabase -> local sync) is git-ignored and no longer used (D63: local database only); without it
# this test is skipped instead of stopping the whole run at collection
sync_databases = pytest.importorskip("db_access.sync", reason="db_access (Supabase sync) not present").sync_databases


def test_db_access_incremental_and_full_sync(pg_databases):
    remote_url = pg_databases.new()
    local_url = pg_databases.new()

    with psycopg.connect(remote_url, autocommit=True) as rconn, psycopg.connect(local_url, autocommit=True) as lconn:
        # 1. Insert a student, course record, and KB skill on remote
        rconn.execute(
            "INSERT INTO student.student (student_id, programme_id, current_year, current_term, cpi) "
            "VALUES ('S9901', 'CHE_BT', 2, '2027-EVEN', 8.1)"
        )
        rconn.execute(
            "INSERT INTO student.course_record (student_id, status, code, term, grade) "
            "VALUES ('S9901', 'completed', 'CHE211', '2026-ODD', 'A')"
        )
        rconn.execute("INSERT INTO kb.skill (id, name, kind) VALUES ('sk_sync_test', 'Sync Test Skill', 'HARD')")

        # Dry run reports changes without writing
        dry = sync_databases(remote_url, local_url, dry_run=True)
        assert dry.tables_changed == 3
        assert dry.total_inserted == 3
        assert lconn.execute("SELECT count(*) FROM student.student").fetchone()[0] == 0

        # Real incremental sync copies the 3 rows
        rep1 = sync_databases(remote_url, local_url)
        assert rep1.tables_changed == 3
        assert rep1.total_inserted == 3
        assert rep1.total_updated == 0
        assert rep1.total_deleted == 0
        assert lconn.execute("SELECT cpi FROM student.student WHERE student_id = 'S9901'").fetchone()[0] == 8.1

        # Second run is a zero-change no-op
        rep2 = sync_databases(remote_url, local_url)
        assert rep2.tables_changed == 0
        assert rep2.total_inserted == 0
        assert rep2.total_updated == 0
        assert rep2.total_deleted == 0

        # 2. Update the student on remote (which fires keep_history on remote -> student.student_history gets 1 row)
        # and delete the course_record
        rconn.execute("UPDATE student.student SET cpi = 8.7 WHERE student_id = 'S9901'")
        rconn.execute("DELETE FROM student.course_record WHERE student_id = 'S9901' AND code = 'CHE211'")

        assert rconn.execute("SELECT count(*) FROM student.student_history").fetchone()[0] == 1
        assert rconn.execute("SELECT count(*) FROM student.course_record_history").fetchone()[0] == 1

        # Sync brings over the updated CPI, the deleted course_record, and both exact history rows
        # without double-firing the local trigger!
        rep3 = sync_databases(remote_url, local_url)
        assert rep3.total_updated == 1
        assert rep3.total_deleted == 1
        assert rep3.total_inserted == 2  # 1 in student_history, 1 in course_record_history

        row = lconn.execute("SELECT cpi, version FROM student.student WHERE student_id = 'S9901'").fetchone()
        assert row == (8.7, 2)
        assert lconn.execute("SELECT count(*) FROM student.course_record").fetchone()[0] == 0
        assert lconn.execute("SELECT count(*) FROM student.student_history").fetchone()[0] == 1
        assert lconn.execute("SELECT count(*) FROM student.course_record_history").fetchone()[0] == 1

        # Verify history row's superseded_at matches remote byte-for-byte
        r_hist = rconn.execute("SELECT cpi, version, superseded_at FROM student.student_history").fetchone()
        l_hist = lconn.execute("SELECT cpi, version, superseded_at FROM student.student_history").fetchone()
        assert r_hist == l_hist
