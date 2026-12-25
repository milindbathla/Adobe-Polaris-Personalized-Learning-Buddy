"""The calendar's replan listener (bridge.CalendarReplanListener): one replan, only for a student with a week."""
from __future__ import annotations

from datetime import datetime, timezone

from agent_gateway.bridge import CalendarReplanListener


class Rec:
    def __init__(self, week: bool):
        self.week, self.replans = week, []

    def has_week(self, sid):
        return self.week

    def replan(self, sid, event, now=None, include_plan=True):
        self.replans.append((sid, event, now))


class Cal:
    def now(self):
        return datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)


EV = {"action": "UPDATE", "student_id": "S1", "actor": "STUDENT", "type": "STUDY_BLOCK", "busy": "BUSY"}


def test_a_student_with_a_week_is_replanned_once_from_the_calendar_clock():
    rec = Rec(week=True)
    CalendarReplanListener(rec, Cal())(EV)
    assert rec.replans == [("S1", "calendar.changed", "2026-12-07T09:00:00+00:00")]


def test_no_week_asked_for_means_no_replan():
    rec = Rec(week=False)
    CalendarReplanListener(rec, Cal())(EV)
    assert rec.replans == []


def test_the_planners_own_writes_free_events_and_exams_do_not_replan():
    rec = Rec(week=True)
    lst = CalendarReplanListener(rec, Cal())
    lst({**EV, "actor": "PLANNER"})
    lst({**EV, "action": "CREATE", "busy": "FREE"})
    lst({**EV, "action": "CREATE", "type": "COMPETITIVE_EXAM"})
    assert rec.replans == []


def test_a_batch_of_edits_replans_once_at_the_end_and_a_quiet_batch_not_at_all():
    rec = Rec(week=True)
    lst = CalendarReplanListener(rec, Cal())
    with lst.batch("S1"):
        lst(EV)
        lst(EV)
        assert rec.replans == []
    assert len(rec.replans) == 1
    with lst.batch("S1"):
        pass
    assert len(rec.replans) == 1
    with lst.batch("S1", replan_after=False):
        lst(EV)
    assert len(rec.replans) == 1
