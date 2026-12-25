"""
Recurrence Expansion Engine for the Calendar Object.
Parses RFC-5545 RRULE strings and expands recurring events into concrete time slots.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import List
from dateutil import rrule

from .models import CalendarEvent

_LOCAL_UNTIL = re.compile(r"UNTIL=(\d{8}(?:T\d{6})?)(?![\dTZ])")


def _until_in_utc(rule: str, start: datetime) -> str:
    """dateutil needs UNTIL in UTC when the start has a zone; a bare UNTIL means the event's local time."""
    if start.tzinfo is None:
        return rule

    def convert(m: re.Match) -> str:
        text = m.group(1) if "T" in m.group(1) else m.group(1) + "T235959"
        local = datetime.strptime(text, "%Y%m%dT%H%M%S").replace(tzinfo=start.tzinfo)
        return f"UNTIL={local.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"

    return _LOCAL_UNTIL.sub(convert, rule)


class RecurrenceEngine:
    @staticmethod
    def expand_event(
        event: CalendarEvent,
        from_dt: datetime,
        to_dt: datetime,
    ) -> List[CalendarEvent]:
        """
        If the event has an RRULE, expands it into concrete instances within [from_dt, to_dt].
        Otherwise, returns [event] if it overlaps the window, or [].
        """
        if not event.rrule:
            if event.end >= from_dt and event.start <= to_dt:
                return [event]
            return []

        # Event duration
        duration = event.end - event.start

        try:
            # Parse the rule string with event.start as dtstart
            rule_str = event.rrule.strip()
            if not rule_str.startswith("RRULE:"):
                rule_str = "RRULE:" + rule_str
            rule_str = _until_in_utc(rule_str, event.start)

            parsed_rule = rrule.rrulestr(rule_str, dtstart=event.start)
            # Find all start timestamps falling in [from_dt - duration, to_dt]
            occurrences = parsed_rule.between(from_dt - duration, to_dt, inc=True)

            expanded = []
            for i, occ_start in enumerate(occurrences):
                occ_end = occ_start + duration
                if occ_end >= from_dt and occ_start <= to_dt:
                    instance = event.model_copy(deep=True)
                    instance.event_id = f"{event.event_id}_occ_{i}"
                    instance.start = occ_start
                    instance.end = occ_end
                    instance.rrule = None  # Instantiated concrete instance
                    expanded.append(instance)

            return expanded
        except Exception as e:
            # Fallback if RRULE parsing encounters issue
            print(f"Warning: Failed to expand RRULE for {event.event_id}: {e}")
            if event.end >= from_dt and event.start <= to_dt:
                return [event]
            return []

