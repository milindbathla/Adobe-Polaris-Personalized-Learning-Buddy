"""The quiz scope read from the skill set (src/skill_set.py quiz_order, D130)."""
from datetime import date
from types import SimpleNamespace

from recommendation_system.src.gap import Contribution, GapEntry
from recommendation_system.src.models import SkillSet, TopicEntry
from recommendation_system.src.skill_set import quiz_order

TODAY = date(2026, 12, 4)


def _graph(*skills):
    teach = lambda s: SimpleNamespace(skill_id=s)  # noqa: E731
    return SimpleNamespace(
        skills={s: SimpleNamespace(kind="NONCOURSE" if s.startswith("nc_") else "HARD") for s in skills},
        topics={"T_GOAL": SimpleNamespace(teaches=[teach("sk_goal")]),
                "T_PRE": SimpleNamespace(teaches=[teach("sk_pre")])})


def _gap(skill, amount, due=None, start=None):
    return GapEntry(skill_id=skill, target=3.0, current=0.0,
                    contributions=[Contribution("GOAL_PRIMARY", "g1", amount, True, due, start)])


def _doc(*entries):
    return SkillSet(student_id="S", topics=[TopicEntry(topic_id=t, study_for="x", stream="GOAL_PRIMARY", prereqs=list(p))
                                            for t, p in entries])


def test_noncourse_and_later_skills_left_out_prerequisites_first_then_deadline():
    gaps = {
        "sk_goal": _gap("sk_goal", 5.0, due=date(2027, 5, 1)),
        "sk_pre": _gap("sk_pre", 0.5, due=date(2027, 5, 1)),
        "sk_course": _gap("sk_course", 1.0, due=date(2026, 12, 20)),
        "sk_later": _gap("sk_later", 9.0, start=date(2027, 1, 5)),     # a course confirmed for next term
        "nc_work": _gap("nc_work", 9.0, due=date(2026, 12, 10)),       # the plan studies it; a quiz cannot
    }
    doc = _doc(("T_PRE", ()), ("T_GOAL", ("T_PRE",)))                 # T_GOAL needs T_PRE first
    rows = quiz_order(_graph(*gaps), gaps, doc, TODAY)
    assert [r["skill_id"] for r in rows] == ["sk_pre", "sk_course", "sk_goal"]
    assert rows[0]["prereq_of"] == ["sk_goal"]
    assert [r["rank"] for r in rows] == [0, 1, 2]


def test_same_deadline_larger_gap_first_and_undated_last():
    gaps = {"a": _gap("a", 1.0, due=date(2027, 1, 1)), "b": _gap("b", 2.0, due=date(2027, 1, 1)), "c": _gap("c", 9.0)}
    assert [r["skill_id"] for r in quiz_order(_graph(*gaps), gaps, _doc(), TODAY)] == ["b", "a", "c"]
