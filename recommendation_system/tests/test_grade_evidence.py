"""Graded courses are evidence on the skills they teach (docs/SIMULATION_OPEN_PROBLEMS.md RC5; CHE_SDE_Y1 C-E: an A
in ESC111 left programming at p 0.16, still "the biggest gap")."""
from __future__ import annotations

import pytest

from recommendation_system.src.service import RecommendationService

SID = "S1024"


def _svc(data_dir):
    return RecommendationService(str(data_dir), calendar_students_dir=str(data_dir / "calendar"))


def test_an_a_raises_the_courses_skills_and_is_recorded_once(data_dir, now):
    s = _svc(data_dir)
    before = s.store.load_inputs(SID).mastery.skills["sk_algorithms"].p_mastery  # 0.2 in the sample
    out = s.update_record(SID, completed=[{"code": "CS202", "grade": "A", "term": "2026-EVEN"}], now=now.isoformat(),
                          replan=False)
    m = s.store.load_inputs(SID).mastery
    after = m.skills["sk_algorithms"].p_mastery
    assert after > before
    assert {r["skill"] for r in out["grade_evidence"]} == {"sk_algorithms", "sk_dsa"}
    rows = [e for e in m.evidence if e.evidence_id.startswith("grade:CS202:")]
    assert len(rows) == 2 and all(e.total > 0 for e in rows)
    again = s.update_record(SID, completed=[{"code": "CS202", "grade": "A", "term": "2026-EVEN"}],
                            now=now.isoformat(), replan=False)
    assert not again.get("grade_evidence")  # the same result sent twice changes nothing
    assert s.store.load_inputs(SID).mastery.skills["sk_algorithms"].p_mastery == after


def test_a_quizzed_skill_keeps_its_value_and_a_missing_grade_counts_as_c_plus(data_dir, now):
    s = _svc(data_dir)
    p0 = s.store.load_inputs(SID).mastery.skills["sk_programming"].p_mastery  # quizzed in the sample
    s.update_record(SID, completed=[{"code": "CS201", "grade": "C", "term": "2026-EVEN"}], now=now.isoformat(),
                    replan=False)
    assert s.store.load_inputs(SID).mastery.skills["sk_programming"].p_mastery == p0  # only questions move it
    out = s.update_record(SID, completed=[{"code": "CS203", "term": "2026-EVEN"}], now=now.isoformat(), replan=False)
    assert {r["grade"] for r in out["grade_evidence"]} == {"C+"}
    m = s.store.load_inputs(SID).mastery
    assert m.skills["sk_web_dev"].p_mastery == 0.6
    assert {e.evidence_strength for e in m.evidence if e.evidence_id.startswith("grade:CS203")} == {"assumed"}


def test_a_corrected_grade_replaces_the_old_one_and_skills_average_their_courses(data_dir, now):
    s = _svc(data_dir)
    s.update_record(SID, completed=[{"code": "CS203", "grade": "B", "term": "2026-EVEN"}], now=now.isoformat(),
                    replan=False)
    b = s.store.load_inputs(SID).mastery.skills["sk_web_dev"].p_mastery
    s.update_record(SID, completed=[{"code": "CS203", "grade": "A", "term": "2026-EVEN"}], now=now.isoformat(),
                    replan=False)
    m = s.store.load_inputs(SID).mastery
    assert m.skills["sk_web_dev"].p_mastery > b
    rows = [e for e in m.evidence if e.skill_id == "sk_web_dev" and e.evidence_id.startswith("grade:")
            and e.invalid_at is None]
    assert m.skills["sk_web_dev"].p_mastery == pytest.approx(sum(e.correct for e in rows) / sum(e.total for e in rows),
                                                              abs=1e-4)
    old = [e for e in m.evidence if e.evidence_id.startswith("grade:CS203:2026-EVEN:sk_web_dev:B")]
    assert len(old) == 1 and old[0].invalid_at is not None  # the old row is closed, not deleted
