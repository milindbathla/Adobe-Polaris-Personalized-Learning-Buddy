"""Onboarding gates: no goal -> nothing is planned; no study hours -> nothing is scheduled; ratings are priors."""
from __future__ import annotations

import pytest

from recommendation_system.src.service import RecServiceError, RecommendationService

SID = "S1024"


def _svc(data_dir):
    return RecommendationService(str(data_dir), calendar_students_dir=str(data_dir / "calendar"))


def _clear_goals(s):
    st = s.store.load_student(SID)
    st.goals.active_goals = []
    s.store.save_goals(SID, st.goals)


def test_no_goal_blocks_planning_and_gaps_with_a_message_the_model_can_act_on(data_dir, now):
    s = _svc(data_dir)
    _clear_goals(s)
    for call in (lambda: s.replan(SID, "initial", now=now.isoformat()), lambda: s.get_gaps(SID),
                 lambda: s.get_plan(SID)):
        with pytest.raises(RecServiceError) as e:
            call()
        assert e.value.code == "GOAL_NEEDED" and "switch_goal" in str(e.value)
    s.add_short_goal(SID, "g1", [{"skill_id": "sk_dsa", "target_level": 2}], "2027-03-01", now=now.isoformat(),
                     replan=False)
    assert s.get_gaps(SID)["count"] >= 0  # a short-term goal is a goal


def test_no_study_hours_means_no_weekly_schedule_but_a_semester_plan(data_dir, now):
    s = _svc(data_dir)
    s.update_preferences(SID, {"hours_per_week": 8}, replan=False)
    s.replan(SID, "initial", now=now.isoformat())
    assert s.get_plan(SID, part="weekly")["plan"]["weekly_plan"]["items"]
    st = s.store.load_student(SID)
    st.preferences.hours_per_week = None
    s.store.save_preferences(SID, st.preferences)
    r = s.replan(SID, "preferences.changed", now=now.isoformat())
    assert r["plan"]["semester_plan"]["terms"] and not r["plan"]["weekly_plan"]["items"]


def test_ratings_are_priors_below_the_bar_and_leave_graded_or_quizzed_skills_alone(data_dir, now):
    s = _svc(data_dir)
    rows = s.rating_topics(SID)["skills"]
    assert rows and all(sk["topics"] for sk in rows)
    sk = rows[0]
    out = s.rate_topics(SID, [{"topic_id": t["topic_id"], "rating": 5} for t in sk["topics"]], now=now.isoformat(),
                        replan=False)
    assert out["rated"]
    m = s.store.load_inputs(SID).mastery
    assert m.skills[sk["skill_id"]].p_mastery == 0.6 and m.skills[sk["skill_id"]].basis == "self_report"
    assert 0.6 < s.orch.engine.graph.rules.mastery_threshold
    with pytest.raises(RecServiceError):
        s.rate_topics(SID, [{"topic_id": "t_nope", "rating": 3}], replan=False)
    quizzed = s.store.load_inputs(SID).mastery.skills["sk_programming"].p_mastery
    s.rate_topics(SID, [{"topic_id": "t_arrays", "rating": 0}], replan=False)
    assert s.store.load_inputs(SID).mastery.skills["sk_programming"].p_mastery == quizzed


def test_get_plan_builds_the_first_plan_for_a_student_without_one(data_dir, now):
    s = _svc(data_dir)
    assert s.store.load_student(SID).plans.current() is None
    out = s.get_plan(SID)
    assert out["current_plan_version"] == 1 and out["plan"]["semester_plan"]["terms"]


def test_skill_progress_gives_the_hours_still_to_study(data_dir, now):
    s = _svc(data_dir)
    s.replan(SID, "initial", now=now.isoformat())
    skills = s.get_skill_progress(SID)["skills"]
    assert skills and all("hours_left" in sk for sk in skills)
    sk = next(x for x in skills if x["topics"])
    assert sk["hours_left"] == round(sum(t["hours_left"] for t in sk["topics"]), 2) and sk["hours_left"] >= 0


def test_the_semester_view_names_each_planned_course(data_dir, now):
    """The chat shows the plan from this view; without titles it looked each course up, one model round at a time."""
    s = _svc(data_dir)
    s.replan(SID, "initial", now=now.isoformat())
    terms = s.get_plan(SID, part="semester")["plan"]["semester_plan"]["terms"]
    planned = [c for t in terms for c in t["courses"]]
    assert planned and all(c.get("title") for c in planned)
    stored = s.store.load_student(SID).plans.current().semester_plan.terms[0].courses[0]
    assert "title" not in stored.model_dump()  # the stored plan keeps codes only
