"""A study window ending at midnight, and range queries over a recurring series."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from agent_gateway.bridge import planner_calendar
from agent_gateway.calendar_tools import load_calendar_package

cal = load_calendar_package()
UTC = timezone.utc


class NoInstitute:
    def events(self):
        return []


class Exams:
    def events(self):
        return [_event("evt_midsem", datetime(2026, 9, 14, tzinfo=UTC))]


def _event(event_id, start, rrule=None):
    return cal.models.CalendarEvent(event_id=event_id, student_id="S1", type=cal.models.EventType.ACADEMIC,
                                    title="x", lock=cal.models.LockLevel.SOFT, source="test", created_by="TEST",
                                    start=start, end=start.replace(hour=1), rrule=rrule)


def test_a_study_window_may_end_at_24():
    day = datetime(2026, 9, 14, tzinfo=UTC)
    slots = cal.derived_views.DerivedViewsEngine.calculate_free_slots([], day, day.replace(day=16),
                                                                preferred_daily_window=(22, 24))
    assert [s.minutes for s in slots] == [120, 120]


def test_a_series_that_started_earlier_is_still_found(tmp_path):
    store = cal.json_store.JSONCalendarStore(base_data_dir=tmp_path, institute=NoInstitute())
    store.create_event(_event("weekly", datetime(2026, 8, 3, tzinfo=UTC), rrule="FREQ=WEEKLY;COUNT=10"))
    store.create_event(_event("ended", datetime(2026, 8, 3, tzinfo=UTC), rrule="FREQ=WEEKLY;COUNT=2"))
    found = store.query("S1", from_dt=datetime(2026, 9, 1, tzinfo=UTC), to_dt=datetime(2026, 9, 20, tzinfo=UTC))
    assert [e.event_id for e in found] == ["weekly"]


def test_the_planner_sees_institute_events(tmp_path):
    store = cal.json_store.JSONCalendarStore(base_data_dir=tmp_path, institute=Exams())
    assert [e["event_id"] for e in planner_calendar(store, "S1")["active_events"]] == ["evt_midsem"]


def test_a_series_with_a_local_until_repeats_up_to_that_day():
    # seeded class events give UNTIL as local time with no zone, which dateutil refuses
    ist = timezone(timedelta(hours=5, minutes=30))
    for until in ("20260817T235959", "20260817"):
        event = _event("cls", datetime(2026, 8, 3, 9, tzinfo=ist), rrule=f"FREQ=WEEKLY;BYDAY=MO;UNTIL={until}")
        event.end = event.start.replace(hour=10)
        found = cal.recurrence.RecurrenceEngine.expand_event(
            event, datetime(2026, 8, 1, tzinfo=ist), datetime(2026, 9, 30, tzinfo=ist))
        assert [e.start.day for e in found] == [3, 10, 17]
