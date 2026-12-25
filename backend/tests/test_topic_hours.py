"""Topic study hours backfill: a course's hours split evenly over its topics (backend/app/ingest/topic_hours.py, D131)."""
from backend.app.ingest.topic_hours import plan

CFG = {"per_credit": 10.0, "default_credits": 3.0}


def _t(tid, course, hours=None):
    return {"id": tid, "course_code": course, "study_hours": hours}


def test_split_evenly_and_existing_hours_kept():
    topics = [_t("A1", "A"), _t("A2", "A"), _t("B1", "B"), _t("B2", "B", 7.0)]
    hours, s = plan(topics, {"A": 9, "B": 6}, CFG)
    assert hours == {"A1": 45.0, "A2": 45.0, "B1": 30.0}     # B2 had hours: kept, but still counts in B's split
    assert s["to_fill"] == 3 and s["courses"] == 2


def test_no_credits_uses_default_and_no_course_is_left_for_a_human():
    hours, s = plan([_t("C1", "C"), _t("X1", None)], {"C": None}, CFG)
    assert hours == {"C1": 30.0}
    assert s["courses_without_credits"] == ["C"] and s["topics_without_course"] == ["X1"]


def test_nothing_to_fill_is_a_no_op():
    hours, s = plan([_t("A1", "A", 5.0)], {"A": 9}, CFG)
    assert hours == {} and s["to_fill"] == 0 and "distribution" not in s
