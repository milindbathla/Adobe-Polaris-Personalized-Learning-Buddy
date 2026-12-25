"""The skill object (D112). Stored: what to learn, one topic list with every prerequisite once, in prerequisite
order, rebuilt only when goals, courses or the KB change. Worked out per plan: hours left, due dates moved
backwards and start dates forwards, so studying the earliest due topic first never reaches a topic before what it
needs."""
from __future__ import annotations

import math
from collections import namedtuple
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import pytest

from recommendation_system.src.calendar_view import CalendarView
from recommendation_system.src.models import ConfirmedCourse, Mastery, SkillSet, StudyWindow, TopicMastery
from recommendation_system.src.service import RecServiceError, RecommendationService
from recommendation_system.src.skill_set import build, made_from, plan, skill_targets
from recommendation_system.src.terms import term_end_date, term_start_date

SID = "S1024"  # current term 2027-EVEN
WEEK = 600     # a typical study week, minutes: 18 h of study take ceil(1080 / (600 / 7)) = 13 days
PREP = 7.2  # prep_hours of the chain's topics (18 h to learn, a share of it to prepare): exam prep plans at these
CHAIN = ["t_thermo_laws", "t_vle", "t_mccabe_thiele"]  # each needs the one before
Job = namedtuple("Job", "topic_id study_for stream goal_id importance start due minutes prereqs skills retry check shares")


def _only(engine, student, current=(), confirmed=(), exam_prep=True):
    """The student with no backlogs, taking ``current`` now and ``confirmed`` later. Exam prep is on: a short-term goal
    on the current courses' skills, so their topics are in the plan (at prep hours); off, they are left to the student."""
    from recommendation_system.src.models import GoalInstance, GoalRequirement
    student.goals.active_goals = [GoalInstance(
        goal_id="exam_prep", profile_ref="custom:exam_prep", horizon="short", target_date=term_end_date(student.profile.current_term),
        skills=[GoalRequirement(skill_id=k, target_level=t.target_level) for c in current
                for k, t in engine.graph.course_skills(c).items()])] if exam_prep and current else []
    student.profile.backlogs = []
    student.profile.current_courses = list(current)
    return SkillSet(student_id=SID, confirmed_courses=[ConfirmedCourse(code=c, term=t) for c, t in confirmed])


def _build(engine, student, now, doc, mastery=None, done=None):
    obj = build(engine.graph, student.profile, student.goals, doc)
    out = plan(engine.graph, obj, mastery or Mastery(student_id=SID), now, WEEK, done)
    return out, {j.topic_id: j for j in out.jobs}


def _days(hours: float) -> timedelta:
    return timedelta(days=math.ceil(hours * 60 / (WEEK / 7)))


def test_prerequisites_join_once_in_order_with_dates_moved(engine, student, now):
    """CHE311 teaches McCabe-Thiele, which needs VLE, which needs the laws of thermodynamics: all three join, the
    prerequisites first; each is due early enough to leave time for what needs it, and starts once what it needs
    can be done."""
    doc = _only(engine, student, current=["CHE311"])
    out, by = _build(engine, student, now, doc)
    pos = [j.topic_id for j in out.jobs]
    assert pos.index("t_thermo_laws") < pos.index("t_vle") < pos.index("t_mccabe_thiele")
    assert len(pos) == len(set(pos))
    assert by["t_mccabe_thiele"].prereqs == ["t_vle"] and by["t_vle"].prereqs == ["t_thermo_laws"]
    end = term_end_date("2027-EVEN")
    assert by["t_mccabe_thiele"].due == end
    assert by["t_vle"].due == end - _days(PREP)
    assert by["t_thermo_laws"].due <= by["t_vle"].due - _days(PREP)
    assert by["t_thermo_laws"].start == now.date()
    assert by["t_vle"].start == now.date() + _days(PREP)
    assert by["t_mccabe_thiele"].start == by["t_vle"].start + _days(PREP)
    # pulled in for distillation, not asked for: the scheduler labels its blocks PREREQUISITE_FIRST
    assert by["t_vle"].study_for == "sk_distillation" and "sk_distillation" not in by["t_vle"].skills


def test_a_shared_prerequisite_in_the_set_itself_is_one_topic(engine, student, now):
    """VLE is both a course topic now (CHE211) and a prerequisite of a course confirmed for next term (CHE311): one
    topic, studied for a CHE211 skill (due first), and due before next term starts."""
    doc = _only(engine, student, current=["CHE211"], confirmed=[("CHE311", "2027-ODD")])
    out, by = _build(engine, student, now, doc)
    assert [j.topic_id for j in out.jobs].count("t_vle") == 1
    assert by["t_vle"].study_for in {"sk_vle", "sk_thermo"} and "sk_vle" in by["t_vle"].skills
    assert by["t_vle"].due <= term_start_date("2027-ODD")
    assert by["t_mccabe_thiele"].start >= term_start_date("2027-ODD")
    assert {"sk_vle", "sk_distillation"} <= set(out.hours_by_skill)


def test_tests_and_study_both_count_as_progress_once(engine, student, now):
    doc = _only(engine, student, current=["CHE311"])
    half = Mastery(student_id=SID, topics={"t_vle": TopicMastery(p_mastery=0.5)})
    assert _build(engine, student, now, doc, half)[1]["t_vle"].minutes == 216
    # 3.6 h studied and a test at 0.3: the larger counts, not the sum
    weak = Mastery(student_id=SID, topics={"t_vle": TopicMastery(p_mastery=0.3)})
    assert _build(engine, student, now, doc, weak, {"t_vle": 216})[1]["t_vle"].minutes == 216
    # a prerequisite completed on questions drops out, and what only it needed is not followed
    done = Mastery(student_id=SID, topics={"t_vle": TopicMastery(p_mastery=0.95)})
    by = _build(engine, student, now, doc, done)[1]
    assert "t_vle" not in by and by["t_mccabe_thiele"].prereqs == []


def test_only_questions_complete_a_topic(engine, student, now):
    """Every study hour done but no question answered: the topic is not completed. It gets a check quiz, not more
    study, and what needs it may go on."""
    doc = _only(engine, student, current=["CHE311"])
    out, by = _build(engine, student, now, doc, None, {"t_thermo_laws": 432})
    assert by["t_thermo_laws"].check and by["t_thermo_laws"].minutes == 15
    assert not by["t_vle"].check and by["t_vle"].minutes == 432
    assert out.hours_by_skill["sk_distillation"] == pytest.approx(14.4)  # the quiz is not study time
    # failing that quiz: studied again, the earlier study hours not counted
    failed = Mastery(student_id=SID, topics={"t_thermo_laws": TopicMastery(p_mastery=0.3, recent_fail=True)})
    t = _build(engine, student, now, doc, failed, {"t_thermo_laws": 432})[1]["t_thermo_laws"]
    assert t.retry and not t.check and t.minutes == math.ceil(PREP * 0.7 * 60)


def test_a_failed_topic_is_retried_within_a_week(engine, student, now):
    doc = _only(engine, student, current=["CHE311"])
    failed = Mastery(student_id=SID, topics={"t_mccabe_thiele": TopicMastery(p_mastery=0.25, recent_fail=True)})
    t = _build(engine, student, now, doc, failed)[1]["t_mccabe_thiele"]
    assert t.retry and t.prereqs == [] and t.due == now.date() + timedelta(days=7)


def test_the_stored_object_changes_only_with_what_it_is_made_of(engine, student, now):
    """Test results and study do not rebuild it; a goal, a course or a confirmed course does."""
    doc = _only(engine, student, current=["CHE311"])
    obj = build(engine.graph, student.profile, student.goals, doc)
    g = engine.graph
    student.mastery.topics["t_vle"] = TopicMastery(p_mastery=0.9)
    assert made_from(g, student.profile, student.goals, obj) == obj.made_from
    student.profile.current_courses.append("CHE211")
    assert made_from(g, student.profile, student.goals, obj) != obj.made_from


def test_a_confirmed_course_brings_every_skill_dated_to_its_term(engine, student):
    """Bundled skills too: a course that teaches C and D adds D although no goal asked for it."""
    g = engine.graph
    code = next(c for c in sorted(g.courses) if len(g.course_skills(c)) >= 2 and "ODD" in g.courses[c].offered_in
                and c not in student.profile.completed_codes | set(student.profile.current_courses)
                | student.profile.backlog_codes)
    ss = SkillSet(student_id=SID, confirmed_courses=[ConfirmedCourse(code=code, term="2027-ODD")])
    targets = [t for t in skill_targets(g, student.profile, student.goals, ss, date(2027, 2, 15)) if t.ref == code]
    assert {t.skill_id for t in targets} == set(g.course_skills(code))
    assert all(t.start == term_start_date("2027-ODD") and t.end == term_end_date("2027-ODD") for t in targets)
    # a confirmation for the current term or earlier is not a later term's course
    old = SkillSet(student_id=SID, confirmed_courses=[ConfirmedCourse(code=code, term="2027-EVEN")])
    assert not [t for t in skill_targets(g, student.profile, student.goals, old) if t.ref == code]


def test_confirm_courses_saves_the_set_and_replans(data_dir, now):
    s = RecommendationService(str(data_dir), calendar_students_dir=str(data_dir / "calendar"))
    with pytest.raises(RecServiceError, match="not after the current term"):
        s.confirm_courses(SID, [{"code": "CS201", "term": "2027-EVEN"}], now=now.isoformat(), replan=False)
    with pytest.raises(RecServiceError, match="unknown course"):
        s.confirm_courses(SID, [{"code": "NOPE1", "term": "2027-ODD"}], now=now.isoformat(), replan=False)
    out = s.confirm_courses(SID, [{"code": "CS201", "term": "2027-ODD"}], now=now.isoformat())
    assert out["skills_added"]["CS201"] == sorted(s.orch.engine.graph.course_skills("CS201"))
    assert out["replan"]["stages_run"] and s.store.load_inputs(SID).skill_set.confirmed_courses[0].code == "CS201"
    plan = s.get_plan(SID)
    placed = {(c["code"], t["term"]) for t in plan["plan"]["semester_plan"]["terms"] for c in t["courses"]}
    assert ("CS201", "2027-ODD") in placed  # held in that term like a pin


def test_the_record_carries_the_programmes_total_credits(data_dir):
    s = RecommendationService(str(data_dir), calendar_students_dir=str(data_dir / "calendar"))
    out = s.get_record(SID)
    assert out["programme_id"] == "BTECH_CHE" and out["programme_total_credits"] == 140  # the sample KB's figure


def test_a_recommended_prerequisite_orders_but_never_blocks(engine, student, now):
    """McCabe-Thiele's need for VLE made recommended (strength 4): VLE still comes first in the order and gains
    McCabe-Thiele's worth, but McCabe-Thiele may start now; a required one (strength 5) waits for all of VLE.
    A goal follows required links only (2026-12-09), so VLE is in the set here as CHE211's own topic, not through
    the recommended link."""
    g = engine.graph
    mt = g.topics["t_mccabe_thiele"]
    doc = _only(engine, student, current=["CHE211", "CHE311"])
    required = _build(engine, student, now, doc)[1]
    try:
        mt.prereq_topics, mt.recommended_topics = [], ["t_vle"]
        out, by = _build(engine, student, now, doc)
    finally:
        mt.prereq_topics, mt.recommended_topics = ["t_vle"], []
    assert by["t_mccabe_thiele"].shares == {"t_vle": 0.0}
    assert by["t_mccabe_thiele"].start == now.date() < required["t_mccabe_thiele"].start
    order = [j.topic_id for j in out.jobs]
    assert order.index("t_vle") < order.index("t_mccabe_thiele")
    assert by["t_vle"].value >= by["t_mccabe_thiele"].value > 0


def test_the_most_valuable_ready_topic_comes_first(engine, student, now):
    """Same due date: the topic more important work hangs on is placed first in the topological order."""
    doc = _only(engine, student, current=["CHE311", "CHE211"])
    out, by = _build(engine, student, now, doc)
    order = [j.topic_id for j in out.jobs]
    assert order.index("t_thermo_laws") < order.index("t_vle") < order.index("t_mccabe_thiele")
    assert by["t_thermo_laws"].value > by["t_vle"].value > 0  # what needs it adds to its worth


def _short(student, now, skill="sk_vle", level=3.0):
    from recommendation_system.src.models import GoalInstance, GoalRequirement
    student.goals.active_goals = [GoalInstance(goal_id="g_short", profile_ref="custom:g_short", horizon="short",
                                               target_date=now.date() + timedelta(days=21),
                                               skills=[GoalRequirement(skill_id=skill, target_level=level)])]
    student.profile.backlogs, student.profile.current_courses = [], []


def test_current_course_topics_are_left_to_the_student_unless_an_exam_goal_covers_them(engine, student, now):
    doc = _only(engine, student, current=["CHE311"], exam_prep=False)
    assert _build(engine, student, now, doc)[0].jobs == []
    doc = _only(engine, student, current=["CHE311"], exam_prep=True)
    assert {"t_mccabe_thiele", "t_vle"} <= set(_build(engine, student, now, doc)[1])


def test_a_short_term_goal_plans_prep_hours_and_mastery_inside_them_ends_it(engine, student, now):
    """The bucket's topics take prep hours while the goal is open. Mastered from questions on the way, a topic leaves
    the queue; still unmastered when the goal closes, it comes back at its full study hours."""
    _short(student, now)
    doc = SkillSet(student_id=SID)
    by = _build(engine, student, now, doc)[1]
    assert by["t_vle"].minutes == round(engine.graph.topics["t_vle"].prep_hours * 60) and by["t_vle"].due == now.date() + timedelta(days=21)
    done = Mastery(student_id=SID, topics={"t_vle": TopicMastery(p_mastery=0.9)})
    assert "t_vle" not in _build(engine, student, now, doc, done)[1]
    student.goals.active_goals[0].status = "CLOSED"
    student.goals.active_goals.append(type(student.goals.active_goals[0])(
        goal_id="g_long", profile_ref="custom:g_long", skills=student.goals.active_goals[0].skills))
    assert _build(engine, student, now, doc)[1]["t_vle"].minutes == round(engine.graph.topics["t_vle"].study_hours * 60)
    assert "t_vle" not in _build(engine, student, now, doc, done)[1]


def test_learning_rate_moves_towards_the_pace_and_scales_topic_and_prep_hours(engine, student, now):
    from recommendation_system.src.skill_set import learn, update_rate
    # 6 h planned, 4 h taken: 1 -> ~1.22, then a faster one moves it less (the step shrinks)
    r1 = update_rate(1.0, 0, 6, 4)
    assert r1 == pytest.approx(1.2247, abs=1e-3)
    r2 = update_rate(r1, 1, 6, 4)
    assert r1 < r2 < 1.5 and r2 - r1 < r1 - 1
    assert update_rate(1.0, 0, 6, 0.01) == pytest.approx(2.0)  # 4x is the most one topic counts; a freak topic is clipped, not trusted
    # the rate shortens the hours left, at prep hours (exam prep) too
    doc = _only(engine, student, current=["CHE311"])
    obj = build(engine.graph, student.profile, student.goals, doc)
    base = {j.topic_id: j for j in plan(engine.graph, obj, Mastery(student_id=SID), now, WEEK).jobs}["t_vle"].minutes
    fast = {j.topic_id: j for j in plan(engine.graph, obj, Mastery(student_id=SID), now, WEEK, None, 1.5).jobs}["t_vle"]
    assert fast.minutes == math.ceil(base / 1.5)
    # a completed topic with study done counts once; one with no study done does not count
    done = Mastery(student_id=SID, topics={"t_vle": TopicMastery(p_mastery=0.95), "t_thermo_laws": TopicMastery(p_mastery=0.95)})
    learn(engine.graph, obj, student.profile, done, {"t_vle": 216})
    assert student.profile.rate_counted == ["t_vle"] and student.profile.learning_rate > 1.0
    after = student.profile.learning_rate
    learn(engine.graph, obj, student.profile, done, {"t_vle": 216})
    assert student.profile.learning_rate == after


def test_check_quizzes_stay_within_the_free_time_of_a_part_week(engine, student):
    """Saturday noon, 06:00-09:00 windows, 9 h a week: this week's free time is the cap pro-rated over what is left
    of it (114 min), less than Sunday's window. Check quizzes beyond it wait for next week, and none is studied."""
    now = datetime.fromisoformat("2027-02-20T12:30:00+05:30")
    prefs = student.preferences.model_copy(update={
        "hours_per_week": 9, "study_windows": [StudyWindow(days=list(range(7)), start="06:00", end="09:00")]})
    cal = CalendarView({}, prefs)
    topic = engine.graph.topics["t_vle"]
    jobs = [Job(f"t_check{i}", "sk_vle", "GRADUATION", None, 1.0, now.date(), None, 15, [], ["sk_vle"], False, True, {})
            for i in range(12)]
    topics = {**engine.graph.topics, **{j.topic_id: topic for j in jobs}}
    with mock.patch.object(engine.graph, "topics", topics):
        out = engine.weekly_scheduler.schedule(cal, student.profile, student.goals, now,
                                               topic_plan=SimpleNamespace(jobs=jobs))
    for summary in out.per_week:
        assert summary.scheduled_minutes <= summary.free
    first, later = out.per_week
    assert first.free == 114
    assert [i.kind for i in out.items] == ["check"] * 12  # every quiz is placed once, none becomes study
    assert first.scheduled_minutes == 105 and later.scheduled_minutes == 75
    assert out.unscheduled == []


def test_the_record_lists_open_short_term_goals(data_dir, now):
    s = RecommendationService(str(data_dir), calendar_students_dir=str(data_dir / "calendar"))
    assert s.get_record(SID)["short_goals"] == []  # the main goal is not one
    skill = sorted(s.orch.engine.graph.skills)[0]
    due = f"{now.year + 1}-01-15"
    s.add_short_goal(SID, "short_x", [{"skill_id": skill, "target_level": 3}], due, now=now.isoformat(), replan=False)
    [goal] = s.get_record(SID)["short_goals"]
    assert (goal["goal_id"], goal["target_date"]) == ("short_x", due)
    assert goal["skills"][0]["name"] == s.orch.engine.graph.skills[skill].name
    assert goal["skills"][0]["target_level"] == 3 and 0 <= goal["skills"][0]["level"] <= 4
