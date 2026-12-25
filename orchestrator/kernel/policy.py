"""Turn pipeline step 5 (code): capability, HARD rules, calendar locks, impact tier, confirmation (main 3.3).

Open decision kept at the plan's current design: a direct T3 student command applies after a clean dry run
with an undo chip; anything proposed by the Personalization Agent needs the student's tap at T3 and above.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from orchestrator.contracts.schemas import PolicyDecision, ResolvedCommand

TIERS: dict[str, str] = {
    "PLAN.explain": "T0", "SIDE_QUESTION": "T0", "WHAT_IF": "T0", "MEMORY.show": "T0", "OFF_TOPIC": "T0",
    "UNSURE": "T0", "STATEMENT": "T2", "CHECKLIST.mark": "T1", "MEMORY.confirm": "T2", "MEMORY.edit": "T2",
    "MEMORY.forget": "T2", "MEMORY.forget_all": "T4", "ASSESS.schedule": "T3", "ASSESS.set_cadence": "T3",
    "CAL.add_event": "T3", "PREF.update": "T3", "PLAN.reject_item": "T3", "PLAN.pin_course": "T4",
    "GOAL.add": "T4", "GOAL.change": "T4", "GOAL.pause": "T4", "PRIORITY.reorder": "T4",
    "ASK_ME": "T0", "CHAT": "T0", "PLAN_TALK": "T0",
    "CAL.change_event": "T3", "CAL.agenda": "T0", "ASSESS.now": "T0", "REMIND.set": "T1",
    "PLAN.prep_series": "T4",  # many calendar events at once: always shown as a card first (journey P5)
}
# who may issue what (least privilege, 9.2). PANEL = the memory panel acting for the student.
CAPABILITIES: dict[str, set[str]] = {
    "STUDENT": set(TIERS),
    "PANEL": set(TIERS),
    "AGENT": {"PREF.update", "ASSESS.set_cadence", "ASSESS.schedule", "PLAN.pin_course", "PLAN.reject_item",
              "GOAL.add", "CHECKLIST.mark"},
    "SCHEDULER": {"ASSESS.schedule", "PLAN.pin_course", "CAL.add_event", "ASSESS.set_cadence", "PREF.update"},
}
USER_CHECKLIST_STATUSES = {"STUDYING", "DONE_SELF"}
TIER_N = {"T0": 0, "T1": 1, "T2": 2, "T3": 3, "T4": 4}


class Policy:
    def __init__(self, today: callable):  # type: ignore[valid-type]
        self.today = today

    def tier_of(self, rc: ResolvedCommand, entry_promoted: bool = False) -> str:
        t = TIERS.get(rc.command, "T4")
        if rc.command == "STATEMENT":
            t = "T1" if rc.args.get("entry_kind") == "FACT" else "T2"
        if rc.command == "MEMORY.edit" and entry_promoted:
            t = "T4" if rc.args.get("promoted_kind") in ("pin", "goal") else "T3"
        if rc.command == "PREF.update" and rc.args.get("field") == "affect_tracking":
            t = "T1"
        return t

    def decide(self, rc: ResolvedCommand, *, entry_promoted: bool = False, execution: Optional[str] = None
               ) -> PolicyDecision:
        tier = self.tier_of(rc, entry_promoted)
        cap_ok = rc.command in CAPABILITIES.get(rc.source, set())
        violations: list[dict[str, str]] = []
        codes: list[str] = []
        a = rc.args
        if rc.command == "CHECKLIST.mark" and a.get("status") not in USER_CHECKLIST_STATUSES:
            violations.append({"rule_id": "MASTERED_IS_ENGINE_ONLY", "detail": "mastery changes only through tests"})
        if rc.command == "ASSESS.schedule" and a.get("date") and date.fromisoformat(str(a["date"])) < self.today():
            violations.append({"rule_id": "PAST_DATE", "detail": "a date that has passed is never booked"})
        if rc.command == "CAL.add_event" and str(a.get("event_type")) not in ("MISC", "CAMPUS", "STUDY_BLOCK"):
            violations.append({"rule_id": "HARD_EVENT_OWNER_ONLY", "detail": "only MISC, CAMPUS or STUDY_BLOCK events"})
        if rc.command == "MEMORY.forget_all" and rc.source != "PANEL" and not a.get("typed_confirmation_ok"):
            codes.append("NEEDS_TYPED_FORGET")
        if rc.modality == "HYPOTHETICAL" and rc.command != "WHAT_IF":
            violations.append({"rule_id": "HYPOTHETICAL_IS_WHAT_IF", "detail": "hypotheticals are dry runs only"})
        n = TIER_N[tier]
        agentish = rc.source == "AGENT" or (rc.source == "SCHEDULER" and execution != "AUTO")
        needs = n >= 4 or (n >= 3 and agentish) or rc.command == "MEMORY.forget_all"
        undo = (n == 1) or (n == 3 and not needs)
        if agentish and n >= 3:
            codes.append("SUGGESTED_BY_BUDDY")
        if not cap_ok:
            codes.append("CAPABILITY_DENIED")
        return PolicyDecision(tier=tier, capability_ok=cap_ok, violations=violations, needs_confirmation=needs,
                              reason_codes=codes, undo=undo)
