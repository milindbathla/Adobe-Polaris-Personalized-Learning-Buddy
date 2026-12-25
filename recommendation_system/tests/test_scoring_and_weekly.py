"""Phase 3a: scorer, calendar adapter, weekly scheduler (UT-05)."""
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta

from recommendation_system.src.calendar_view import CalendarView, Interval, subtract
from recommendation_system.src.models import Preferences
from recommendation_system.src.weekly_scheduler import scheduler_settings


def _ranked(engine, st, now):
    gap = engine.stage_gap(st)
    return engine.stage_score(st, gap, engine.stage_candidates(st, gap, now), now)


def test_deterministic_scoring(engine, student, now):
    """UT-05: three runs -> identical order and identical scores."""
    runs = [[(s.cand_id, s.score, s.features) for s in _ranked(engine, student, now)] for _ in range(3)]
    assert runs[0] == runs[1] == runs[2]
    scores = [s for _, s, _ in runs[0]]
    assert scores == sorted(scores, reverse=True)


def test_ties_broken_by_id(engine, student, now):
    ranked = _ranked(engine, student, now)
    base = next(s.candidate for s in ranked if s.candidate.kind == "practice")
    twins = [replace(base, cand_id="G4:zzz", ref_id="zzz"), replace(base, cand_id="G4:aaa", ref_id="aaa")]
    gap = engine.stage_gap(student)
    out = engine.scorer.rank(twins, engine.context(student, gap, now), 600)
    assert out[0].score == out[1].score
    assert [s.cand_id for s in out] == ["G4:aaa", "G4:zzz"]


def test_calendar_free_slots_subtract_busy_and_rrule(student, now):
    cal = CalendarView(student.calendar, student.preferences)
    mon = now.replace(hour=0)
    slots = cal.free_slots(mon, mon + timedelta(days=1))
    # Monday window 18:00-22:00 minus gym 18:00-19:00 (weekly RRULE)
    assert [(s.start.hour, s.end.hour) for s in slots] == [(19, 22)]
    # Saturday family trip blocks every window
    sat = mon + timedelta(days=5)
    assert cal.free_slots(sat, sat + timedelta(days=1)) == []
    assert cal.goal_hours_factor(mon + timedelta(days=7), mon + timedelta(days=14)) == 0.5
    assert cal.free_minutes(mon, mon + timedelta(days=7)) == 14 * 60


def test_calendar_precomputed_free_slots_override(now):
    cal = CalendarView({"free_slots": [{"start": "2027-02-15T18:00:00+05:30",
                                        "end": "2027-02-15T20:00:00+05:30"}]}, Preferences())
    assert sum(i.minutes for i in cal.free_slots(now, now + timedelta(days=7))) == 120


def test_interval_subtract():
    t0 = datetime(2027, 1, 1, 10)
    h = lambda n: t0 + timedelta(hours=n)  # noqa: E731
    out = subtract([Interval(h(0), h(4))], [Interval(h(1), h(2))])
    assert out == [Interval(h(0), h(1)), Interval(h(2), h(4))]


def _study_key(i):
    """One task: the skill and its due date (a skill's prerequisites due earlier are a task of their own)."""
    due = next((r for r in i.reason_trace.rule_ids if r.startswith("DUE:")), "")
    return i.reason_trace.gap_skill, due


def test_weekly_schedule_respects_slots_and_rules(engine, student, now):
    plan = engine.stage_weekly(student, now, engine.stage_gap(student, now))
    # the schedule runs to the goal's deadline; its first two weeks are the ones written into the calendar
    assert plan.horizon_weeks[:2] == ["2027-W07", "2027-W08"] and len(plan.horizon_weeks) > 2
    assert plan.calendar_weeks == ["2027-W07", "2027-W08"]
    cal = engine.calendar_view(student)
    last = max(i.scheduled_time + timedelta(minutes=i.minutes) for i in plan.items)
    busy = cal.busy(now, last)
    for it in plan.items:
        end = it.scheduled_time + timedelta(minutes=it.minutes)
        assert it.scheduled_time >= now
        assert not any(b.start < end and it.scheduled_time < b.end for b in busy), it.rec_id
    # no overlapping items
    spans = sorted((i.scheduled_time, i.scheduled_time + timedelta(minutes=i.minutes)) for i in plan.items)
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))
    # exam prep is a short-term goal now (D186): no flat "prep" items are reserved for a HARD event
    assert not [i for i in plan.items if "HARD_EVENT_PREP" in i.reason_trace.rule_ids]
    study = [i for i in plan.items if i.kind == "study"]
    assert study
    cfg = scheduler_settings()
    for i in study:
        assert i.minutes <= cfg["block_unit_minutes"] and i.topic_ids and i.topic_ids[0] == i.ref_id
    # whole hours: a shorter block is a task's last minutes or a gap shorter than an hour
    assert sum(i.minutes == cfg["block_unit_minutes"] for i in study) >= len(study) / 2
    per_day = Counter((_study_key(i), i.scheduled_time.date()) for i in study)
    assert max(per_day.values()) <= cfg["max_blocks_per_task_per_day"]
    for w in plan.per_week:
        assert w.scheduled_minutes <= w.free
    # default exam mode keeps goal time; exam revision is added instead
    assert plan.per_week[1].goal_hours_factor == 1.0


def test_study_blocks_of_different_tasks_are_mixed(engine, student, now, monkeypatch):
    """Tasks are interleaved, not run one after another: AABCAAAABBBCC, not AAAAAABBBBCCC. With no exam prep in the
    way, several tasks show up on the first study day and on the same days later on."""
    from recommendation_system.src.models import GoalInstance, GoalRequirement
    # exam prep is a short-term goal on the current courses' skills: their topics are in the plan
    student.goals.active_goals.append(GoalInstance(
        goal_id="exam_prep", profile_ref="custom:exam_prep", horizon="short", target_date=now.date() + timedelta(days=30),
        skills=[GoalRequirement(skill_id=k, target_level=t.target_level) for c in student.profile.current_courses
                for k, t in engine.graph.course_skills(c).items()]))
    plan = engine.stage_weekly(student, now, engine.stage_gap(student, now))
    study = sorted((i for i in plan.items if i.kind == "study" and i.week == "2027-W07"),
                   key=lambda i: i.scheduled_time)
    tasks = [_study_key(i) for i in study]
    assert len(set(tasks)) >= 2
    # the first blocks of the week are not all one task
    first = tasks[:len(set(tasks))]
    assert len(set(first)) >= 2, tasks
    days = {i.scheduled_time.date() for i in study}
    assert len(days) >= 3, sorted(days)


def test_an_hour_is_split_over_two_short_gaps(engine, student, now, monkeypatch):
    """Only 30-minute gaps free: each hour of study goes half into one gap and half into a later one."""
    gaps = [{"start": f"2027-02-{d}T{h}:00:00+05:30", "end": f"2027-02-{d}T{h}:30:00+05:30"}
            for d in range(15, 22) for h in (18, 20)]
    student.calendar = {"free_slots": gaps}
    plan = engine.stage_weekly(student, now, engine.stage_gap(student, now))
    study = [i for i in plan.items if i.kind == "study" and i.week == "2027-W07"]
    assert study and all(i.minutes == 30 for i in study)


def test_a_studied_out_topic_gets_a_check_quiz_not_more_study(engine, student, now, monkeypatch):
    from recommendation_system.src.skill_set import TopicPlan
    real = engine.topic_plan

    def studied(st, when):
        tp = real(st, when)
        j = tp.jobs[0]
        j.check, j.minutes = True, scheduler_settings()["check_quiz_minutes"]
        return TopicPlan(tp.jobs, tp.hours_by_skill, tp.warnings)

    monkeypatch.setattr(engine, "topic_plan", studied)
    plan = engine.stage_weekly(student, now, engine.stage_gap(student, now))
    first = studied(student, now).jobs[0].topic_id
    checks = [i for i in plan.items if i.kind == "check"]
    assert [i.ref_id for i in checks] == [first] and checks[0].minutes == 15
    assert "TOPIC_CHECK" in checks[0].reason_trace.rule_ids
    assert not [i for i in plan.items if i.kind == "study" and first in i.topic_ids]


def test_hours_options_suggest_the_smallest_budget_that_fits(engine, student, now):
    from recommendation_system.src.hours_options import budgets, hours_options
    assert budgets(18) == [21, 23, 24][:len(budgets(18))]  # fewer on a small machine, never a flat 120 %
    b = budgets(18)
    assert all(y - x < b[0] - 18 for x, y in zip(b, b[1:]))  # each step smaller than the first
    student.preferences.hours_per_week = 2
    gaps = engine.stage_gap(student, now)
    out = hours_options(engine, student, now, gaps)
    assert student.preferences.hours_per_week == 2  # the runs plan on copies
    assert not out["fits"] and out["clashes"]
    assert [o["hours_per_week"] for o in out["options"]] == budgets(2)
    fit = [o["hours_per_week"] for o in out["options"] if o["fits"]]
    assert out["smallest_fit_hours"] == (fit[0] if fit else None)


def test_schedule_runs_to_the_goal_deadline_capped():
    from datetime import date, datetime as dt, timezone

    from recommendation_system.src.models import GoalInstance, Goals
    from recommendation_system.src.pipeline import calendar_weeks, schedule_weeks

    mon = dt(2027, 2, 15, 8, tzinfo=timezone.utc)
    goal = lambda d, stream="GOAL_PRIMARY": GoalInstance(goal_id="g", profile_ref="p", target_date=d, stream=stream)  # noqa: E731
    assert schedule_weeks(Goals(student_id="s", active_goals=[goal(None)]), mon) == calendar_weeks()
    assert schedule_weeks(Goals(student_id="s", active_goals=[goal(date(2027, 4, 11))]), mon) == 8
    assert schedule_weeks(Goals(student_id="s", active_goals=[goal(date(2027, 2, 16))]), mon) == calendar_weeks()
    assert schedule_weeks(Goals(student_id="s", active_goals=[goal(date(2040, 1, 1))]), mon) == 104
    # the main goal's deadline decides, not a later secondary one
    both = [goal(date(2027, 4, 11)), goal(date(2030, 1, 1), "GOAL_SECONDARY")]
    assert schedule_weeks(Goals(student_id="s", active_goals=both), mon) == 8
