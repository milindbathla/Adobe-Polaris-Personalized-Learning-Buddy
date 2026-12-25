"""Goal study that schedules study, on the right topics (demo account S5099, 2026-12-09).

S5099's short-term DSA goal planned 77 fifteen-minute check quizzes and no study:
  * every goal-workbook topic had 0 study and prep hours (the workbook lists no resource to time most of them by), and
    0 hours left counted as "studied out", so each got a check quiz on something never studied;
  * a drone track's frames and rigid-body topics and a UX track's design topics came in under DSA, pulled by the
    "recommended" links of two topics that the title rules had wrongly tagged as teaching DSA.
"""
from __future__ import annotations

from recommendation_system.src.models import Mastery, TopicMastery
from recommendation_system.src.skill_set import (build, commitment_topics, learn, nominal_hours, plan,
                                                 skill_targets, topic_hours_left)

SID = "S1024"


def _zero_hours(monkeypatch, graph, tid: str) -> None:
    monkeypatch.setattr(graph.topics[tid], "study_hours", 0.0)
    monkeypatch.setattr(graph.topics[tid], "prep_hours", 0.0)


def test_a_topic_with_no_hours_is_studied_for_the_default_not_taken_as_studied_out(engine, monkeypatch):
    g = engine.graph
    _zero_hours(monkeypatch, g, "t_vle")
    assert topic_hours_left(g, Mastery(student_id=SID), "t_vle") == 1.0
    assert topic_hours_left(g, Mastery(student_id=SID), "t_vle", prep=True) == 0.4
    # a topic the KB does time keeps its own hours
    assert nominal_hours(g, "t_mccabe_thiele") == g.topics["t_mccabe_thiele"].study_hours > 0


def test_a_no_hours_topic_becomes_study_not_a_check_quiz(engine, student, now, monkeypatch):
    g = engine.graph
    doc = build(g, student.profile, student.goals, None)
    tid = doc.topics[0].topic_id
    _zero_hours(monkeypatch, g, tid)
    job = next(j for j in plan(g, doc, Mastery(student_id=SID), now, 600).jobs if j.topic_id == tid)
    assert not job.check and job.minutes == (24 if doc.topics[0].prep else 60)


def test_the_learning_rate_counts_a_no_hours_topic_against_the_default(engine, student, monkeypatch):
    g = engine.graph
    doc = build(g, student.profile, student.goals, None)
    entry = next(t for t in doc.topics if not t.prep)
    _zero_hours(monkeypatch, g, entry.topic_id)
    mastery = Mastery(student_id=SID)
    mastery.topics[entry.topic_id] = TopicMastery(topic_id=entry.topic_id, p_mastery=1.0)
    profile = student.profile.model_copy(deep=True)
    profile.learning_rate, profile.rate_counted = 1.0, []
    learn(g, doc, profile, mastery, {entry.topic_id: 30.0})  # 1 h planned, done in 30 min: faster than planned
    assert entry.topic_id in profile.rate_counted and profile.learning_rate > 1.0


def test_a_goal_skill_follows_required_prerequisites_only(engine, student, monkeypatch):
    g = engine.graph
    target = next(t for t in skill_targets(g, student.profile, student.goals, None) if t.source == "goal"
                  and commitment_topics(g, t))
    root = commitment_topics(g, target)[0]
    before = {t.topic_id for t in build(g, student.profile, student.goals, None).topics}
    stray = next(tid for tid in sorted(g.topics) if tid not in before and not g.topics[tid].prereq_topics)
    monkeypatch.setattr(g.topics[root], "recommended_topics", [*g.topics[root].recommended_topics, stray])
    after = {t.topic_id for t in build(g, student.profile, student.goals, None).topics}
    assert root in after and stray not in after


def test_course_exam_prep_studies_only_that_courses_topics(engine, student):
    """A quiz on CHE201 (S5098, 2026-12-10) planned 101 blocks: its skills were studied through every topic in the
    KB teaching them (CHE331, EE, MBA courses). Exam prep for a course keeps to the course's own topics."""
    from datetime import date

    from recommendation_system.src.models import GoalInstance, GoalRequirement
    g = engine.graph
    # a skill that topics of two or more courses teach
    skill, code = next((k, sorted(cs)[0]) for k, rows in g.topics_by_skill.items()
                       if len(cs := {g.topics[t].course_code for t, _ in rows if g.topics[t].course_code}) > 1)
    goal = GoalInstance(goal_id="exam_x", profile_ref="custom:exam_x", target_date=date(2027, 3, 1), horizon="short",
                        skills=[GoalRequirement(skill_id=skill, target_level=5.0)], course_code=code)
    goals = student.goals.model_copy(update={"active_goals": [goal]})
    t = next(x for x in skill_targets(g, student.profile, goals, None) if x.ref == "exam_x")
    assert t.course == code and t.prep
    own = commitment_topics(g, t)
    assert own and all(g.topics[tid].course_code == code for tid in own)
    # the same goal without a course is studied through every topic teaching the skill, as before
    wide = commitment_topics(g, t.__class__(**{**t.__dict__, "course": None}))
    assert set(own) < set(wide)


def test_a_goals_short_lanes_join_its_biggest_lane_instead_of_waiting():
    """CHE201 quiz in 5 days: each of 6 topics was a 7-minute lane of its own skill, under the 15-minute shortest
    block, so only the one 21-minute lane was scheduled. A goal's short lanes now go into its biggest lane."""
    from datetime import date

    from recommendation_system.src.weekly_scheduler import Task, pool_short_lanes
    d = date(2026, 12, 15)
    lanes = {k: Task(k, k, "GOAL_SECONDARY", g, 1.0, d, d, m)
             for k, g, m in [("heat", "exam", 21), ("sep", "exam", 7), ("safety", "exam", 7),
                             ("dsa", "sde", 60), ("misc", "sde", 7), ("course", None, 7)]}
    out = pool_short_lanes({k: t.minutes for k, t in lanes.items()}, lanes, 15)
    assert out["heat"] == 35 and out["sep"] == out["safety"] == 0
    assert out["dsa"] == 67 and out["misc"] == 0
    assert out["course"] == 7  # a lane outside any goal is left as it was
    assert sum(out.values()) == 21 + 7 + 7 + 60 + 7 + 7  # the week's total never grows
