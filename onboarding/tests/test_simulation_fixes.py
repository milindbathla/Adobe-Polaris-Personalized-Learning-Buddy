"""Regression tests for two onboarding fixes found by the S1 end-to-end simulation (simulation/fix_log.py).

1. A typed course row with no grade from a past term is a completed course (grade unknown), not a current one.
2. ``start(new_student_id=...)`` onboards a new student under a given free synthetic id, and refuses an id that is
   taken or malformed, so it can never overwrite a record.
"""
from __future__ import annotations

import pytest

from onboarding import config as C
from onboarding import gradesheet as GS
from onboarding.flow import _past_ungraded_completed
from onboarding.models import NOT_SURE, AnswerIn
from onboarding.service import OnboardingError

ROWS = ["MTH111 2024-ODD", "ESC111 2025-EVEN", "BSE211 A 2025-ODD", "BSE311 2026-ODD", "CHE221"]


def _parse():
    return GS.parse_lines(ROWS, C.thresholds()["evidence"]["grade_scale"])


def test_past_ungraded_rows_were_current_before_fix():
    """The parser on its own (the pre-fix behaviour) reads every ungraded row as being taken now."""
    st = {r.code: r.status for r in _parse().courses}
    assert st["MTH111"] == "current" and st["ESC111"] == "current"


def test_past_ungraded_rows_become_completed():
    ext = _parse()
    _past_ungraded_completed(ext, "2026-ODD")
    st = {r.code: (r.status, r.grade) for r in ext.courses}
    assert st["MTH111"] == ("completed", None)       # past term, no grade: completed, grade unknown
    assert st["ESC111"] == ("completed", None)
    assert st["BSE211"] == ("completed", "A")        # graded rows untouched
    assert st["BSE311"] == ("current", None)         # the running term: being taken now
    assert st["CHE221"] == ("current", None)         # no term given: the parser's reading stands
    assert sum("grade unknown" in w for w in ext.warnings) == 2


def test_no_current_term_changes_nothing():
    ext = _parse()
    _past_ungraded_completed(ext, None)
    assert {r.code: r.status for r in ext.courses}["MTH111"] == "current"


def test_new_student_id_is_used_at_commit(svc, conn):
    from onboarding.tests.test_onboarding_db import drive, pick
    view = svc.start(new_student_id="S77")
    policy = {
        "consent_uploads": pick("no"), "programme": pick("BTECH_CHE"), "year_of_study": pick("3"),
        "manual_courses": lambda q: AnswerIn(question_id=q.id, value="MTH111 2024-ODD\nCHE311 2026-ODD"),
        "cpi": lambda q: AnswerIn(question_id=q.id, value=8.7),
        "goal_mode": pick("know"), "goal_text": lambda q: AnswerIn(question_id=q.id, value="software engineer"),
        "hours_per_week": pick("5"), "skills_known": lambda q: AnswerIn(question_id=q.id, selected=[NOT_SURE]),
        "diagnostic_offer": pick("no"), "review": pick("build"),
    }
    view, _ = drive(svc, view, policy)
    assert view.done and view.progress["student_id"] == "S77"
    from recommendation_system.src.pg_store import PgStore
    p = PgStore(svc.conninfo).load_inputs("S77").profile
    # the typed MTH111 is read as the KB's course, MTH111M (D115)
    assert {c.code for c in p.completed_courses} >= {"MTH111M"} and p.current_courses == ["CHE311"]
    with pytest.raises(OnboardingError, match="already taken"):
        svc.start(new_student_id="S77")


def test_new_student_id_refusals(svc, conn):
    with pytest.raises(OnboardingError, match="must look like"):
        svc.start(new_student_id="S-77")
    with pytest.raises(OnboardingError, match="not both"):
        svc.start(student_id="S1024", new_student_id="S78")
    taken = conn.execute("SELECT student_id FROM student.student LIMIT 1").fetchone()["student_id"]
    with pytest.raises(OnboardingError, match="already taken"):
        svc.start(new_student_id=taken)
