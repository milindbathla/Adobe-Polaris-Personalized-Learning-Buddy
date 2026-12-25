"""
Lock Manager & Dry-Run Simulator for the Calendar Object.
Enforces HARD, SOFT, and FLEXIBLE constraints, and provides zero-I/O proposal diffing.
"""

from __future__ import annotations

import copy
from typing import Dict, List

from .derived_views import DerivedViewsEngine
from .models import (
    CalendarEvent,
    EventType,
    LockLevel,
    ProposalResult,
    ProposedChange,
)


class LockViolationError(Exception):
    """Raised when an illegal modification to a locked event is attempted."""
    pass


class LockManager:
    @staticmethod
    def check_create_permission(
        event: CalendarEvent,
        actor: str,
        is_student_confirmed: bool = False,
    ) -> None:
        """
        Enforces creation permissions per Section 5.4:
        - Agent may create MISC/CAMPUS only when the student asked (is_student_confirmed=True).
        """
        if actor == "AGENT" and event.type in (EventType.MISC, EventType.CAMPUS):
            if not is_student_confirmed:
                raise LockViolationError(
                    f"Agent may create {event.type.value} events only when the student explicitly asked."
                )

    @staticmethod
    def check_mutation_permission(
        event: CalendarEvent,
        actor: str,
        is_student_confirmed: bool = False,
    ) -> None:
        """
        Enforces mutation permissions per Section 5.4:
        - HARD: Refused unless created_by == 'STUDENT' and (actor == 'STUDENT' or is_student_confirmed).
        - SOFT: Requires explicit student confirmation if initiated by agent/planner.
        - FLEXIBLE: Free to move.
        """
        if event.lock == LockLevel.HARD:
            student_owns_it = event.created_by == "STUDENT"
            authorized = student_owns_it and (actor == "STUDENT" or is_student_confirmed)
            if not authorized:
                raise LockViolationError(
                    f"Event '{event.title}' ({event.event_id}) has lock=HARD. "
                    f"Only student-owned events can be mutated by the student or with student confirmation."
                )

        if event.lock == LockLevel.SOFT:
            if actor != "STUDENT" and not is_student_confirmed:
                raise LockViolationError(
                    f"Event '{event.title}' ({event.event_id}) has lock=SOFT. "
                    f"Student confirmation is required before mutating it."
                )

    @staticmethod
    def simulate_proposal(
        active_events: List[CalendarEvent],
        changes: List[ProposedChange],
    ) -> ProposalResult:
        """
        Simulates proposed batch changes in pure RAM without writing to disk.
        Returns the diff, conflicts, and whether confirmation is needed.
        """
        cloned_events = [copy.deepcopy(ev) for ev in active_events]
        event_map: Dict[str, CalendarEvent] = {ev.event_id: ev for ev in cloned_events}

        created_count = 0
        updated_count = 0
        cancelled_count = 0
        needs_confirmation = False

        for change in changes:
            if change.action == "CREATE" and change.event_data:
                new_ev = CalendarEvent.model_validate(change.event_data)
                event_map[new_ev.event_id] = new_ev
                created_count += 1
                if new_ev.lock == LockLevel.SOFT:
                    needs_confirmation = True

            elif change.action == "UPDATE" and change.event_id and change.patch:
                target = event_map.get(change.event_id)
                if not target:
                    continue
                if target.lock == LockLevel.HARD:
                    raise LockViolationError(
                        f"Cannot update HARD event '{target.title}' in proposal."
                    )
                if target.lock == LockLevel.SOFT:
                    needs_confirmation = True

                data = target.model_dump()
                for k, v in change.patch.items():
                    data[k] = v
                updated_ev = CalendarEvent.model_validate(data)
                event_map[change.event_id] = updated_ev
                updated_count += 1

            elif change.action == "CANCEL" and change.event_id:
                target = event_map.get(change.event_id)
                if not target:
                    continue
                if target.lock == LockLevel.HARD:
                    raise LockViolationError(
                        f"Cannot cancel HARD event '{target.title}' in proposal."
                    )
                if target.lock == LockLevel.SOFT:
                    needs_confirmation = True

                event_map.pop(change.event_id)
                cancelled_count += 1

        simulated_events = list(event_map.values())
        conflicts = DerivedViewsEngine.detect_conflicts(simulated_events)

        return ProposalResult(
            diff={
                "created": created_count,
                "updated": updated_count,
                "cancelled": cancelled_count,
                # the student's own events: institute-wide ones (student_id "ALL") are in the simulation for
                # conflicts but are not the student's to count
                "total_active_after": sum(1 for e in simulated_events if e.student_id != "ALL"),
            },
            conflicts=conflicts,
            needs_confirmation=needs_confirmation,
        )
