"""
Derived Views Engine for the Calendar Object.
Executes pure in-memory interval arithmetic for free_slots, load_curve, deadline_horizon, and conflicts.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Tuple

from .models import (
    BusyStatus,
    CalendarEvent,
    Conflict,
    EventStatus,
    FreeSlot,
    LockLevel,
)
from .recurrence import RecurrenceEngine


def merge_intervals(intervals: List[Tuple[datetime, datetime]]) -> List[Tuple[datetime, datetime]]:
    """Merges overlapping and adjacent time intervals."""
    if not intervals:
        return []
    sorted_intervals = sorted(intervals, key=lambda x: x[0])
    merged = [sorted_intervals[0]]
    for current_start, current_end in sorted_intervals[1:]:
        last_start, last_end = merged[-1]
        if current_start <= last_end:
            merged[-1] = (last_start, max(last_end, current_end))
        else:
            merged.append((current_start, current_end))
    return merged


class DerivedViewsEngine:
    @staticmethod
    def calculate_free_slots(
        events: List[CalendarEvent],
        from_dt: datetime,
        to_dt: datetime,
        min_minutes: int = 30,
        preferred_daily_window: Tuple[int, int] = (8, 22),  # 08:00 to 22:00
    ) -> List[FreeSlot]:
        """
        Subtracts BUSY active events (and expanded recurrences) from daily preferred study windows.
        """
        # Expand any recurring events within the window
        concrete_events: List[CalendarEvent] = []
        for ev in events:
            if ev.rrule:
                concrete_events.extend(RecurrenceEngine.expand_event(ev, from_dt, to_dt))
            else:
                concrete_events.append(ev)

        busy_intervals: List[Tuple[datetime, datetime]] = []
        for ev in concrete_events:
            if ev.busy == BusyStatus.BUSY and ev.status != EventStatus.CANCELLED:
                ev_start = max(ev.start, from_dt)
                ev_end = min(ev.end, to_dt)
                if ev_start < ev_end:
                    busy_intervals.append((ev_start, ev_end))

        merged_busy = merge_intervals(busy_intervals)

        free_slots: List[FreeSlot] = []
        current_day = from_dt.date()
        end_day = to_dt.date()

        while current_day <= end_day:
            # offsets from midnight, not .replace(hour=...): a window may end at 24
            midnight = datetime.combine(current_day, datetime.min.time(), tzinfo=from_dt.tzinfo)
            day_window_start = midnight + timedelta(hours=preferred_daily_window[0])
            day_window_end = midnight + timedelta(hours=preferred_daily_window[1])

            slot_cursor = max(day_window_start, from_dt)
            window_limit = min(day_window_end, to_dt)

            if slot_cursor < window_limit:
                day_busy = [
                    (max(slot_cursor, b_start), min(window_limit, b_end))
                    for b_start, b_end in merged_busy
                    if b_start < window_limit and b_end > slot_cursor
                ]
                day_busy = merge_intervals(day_busy)

                for b_start, b_end in day_busy:
                    if b_start > slot_cursor:
                        duration_mins = int((b_start - slot_cursor).total_seconds() / 60)
                        if duration_mins >= min_minutes:
                            free_slots.append(
                                FreeSlot(start=slot_cursor, end=b_start, minutes=duration_mins)
                            )
                    slot_cursor = max(slot_cursor, b_end)

                if slot_cursor < window_limit:
                    duration_mins = int((window_limit - slot_cursor).total_seconds() / 60)
                    if duration_mins >= min_minutes:
                        free_slots.append(
                            FreeSlot(start=slot_cursor, end=window_limit, minutes=duration_mins)
                        )

            current_day += timedelta(days=1)

        return free_slots

    @staticmethod
    def calculate_load_curve(
        events: List[CalendarEvent],
        week_start: datetime,
        week_end: datetime,
        baseline_hard_hours: float = 15.0,
    ) -> float:
        """
        Calculates goal_hours_factor for a given week.
        During exam weeks, factor drops below 1.0 (down to 0.20) to dampen elective study.
        """
        hard_hours = 0.0
        declared = 1.0
        for ev in events:
            if ev.status == EventStatus.CANCELLED:
                continue
            ev_start = max(ev.start, week_start)
            ev_end = min(ev.end, week_end)
            if ev_start >= ev_end:
                continue
            # an event may state the week's factor itself (an institute exam window, D44)
            declared = min(declared, float(getattr(ev.impact, "goal_hours_factor", 1.0) or 1.0))
            # only timed, busy HARD papers count as exam hours: an all-day exam window is not 144 hours of exams
            if ev.lock == LockLevel.HARD and not ev.all_day and ev.busy == BusyStatus.BUSY:
                hard_hours += (ev_end - ev_start).total_seconds() / 3600.0

        factor = 1.0
        if hard_hours > baseline_hard_hours:
            factor = max(0.20, round(1.0 - ((hard_hours - baseline_hard_hours) * 0.05), 2))
        return min(factor, declared)

    @staticmethod
    def calculate_deadline_horizon(
        events: List[CalendarEvent],
        from_dt: datetime,
        horizon_days: int = 14,
    ) -> List[dict]:
        """
        Retrieves all upcoming HARD events with preparation windows within horizon_days.
        """
        horizon_end = from_dt + timedelta(days=horizon_days)
        prep_items = []

        for ev in events:
            if (
                ev.lock == LockLevel.HARD
                and ev.status == EventStatus.SCHEDULED
                and ev.prep.lead_days > 0
                and from_dt <= ev.start <= horizon_end
            ):
                prep_start = ev.start - timedelta(days=ev.prep.lead_days)
                prep_items.append({
                    "event_id": ev.event_id,
                    "title": ev.title,
                    "event_start": ev.start,
                    "lead_days": ev.prep.lead_days,
                    "est_hours": ev.prep.est_hours,
                    "prep_window_start": prep_start,
                    "prep_window_end": ev.start,
                    "course_code": ev.links.course_code,
                })

        return sorted(prep_items, key=lambda x: x["event_start"])

    @staticmethod
    def detect_conflicts(events: List[CalendarEvent]) -> List[Conflict]:
        """
        Detects overlapping BUSY events.
        """
        conflicts = []
        active_busy = [
            ev for ev in events
            if ev.busy == BusyStatus.BUSY and ev.status != EventStatus.CANCELLED
        ]
        sorted_events = sorted(active_busy, key=lambda x: x.start)

        for i in range(len(sorted_events)):
            for j in range(i + 1, len(sorted_events)):
                ev1 = sorted_events[i]
                ev2 = sorted_events[j]
                if ev2.start < ev1.end:
                    conflicts.append(
                        Conflict(
                            event_ids=[ev1.event_id, ev2.event_id],
                            kind="OVERLAP",
                            description=f"Overlap between '{ev1.title}' and '{ev2.title}'",
                            suggestion=f"Reschedule {ev2.title if ev2.lock != LockLevel.HARD else ev1.title}",
                        )
                    )
                else:
                    break

        return conflicts

