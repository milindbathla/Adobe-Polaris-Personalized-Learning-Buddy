"""System-wide invariants (Plan 1 design principles, 9 guardrails, 12 metrics), checked after every test.

Each check returns a list of violation strings; ``check_all`` runs them all. The harness fixture calls it at
teardown, so every scenario in every test module is also an invariant test.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Callable

SID = "S1024"
ACTIONABLE = {"INTENT", "COMMITMENT", "PREFERENCE", "CONSTRAINT", "SCHEDULED_INTENT"}
T4_CHANGES = {"PLAN.pin_course", "GOAL.add", "GOAL.change", "GOAL.pause", "PRIORITY.reorder"}
NO_AUDIT_EVENTS = {"turn.committed", "intent.due"}


def _turns(orc: Any) -> dict[str, dict[str, Any]]:
    return {t["turn_id"]: t for t in orc.turns.all(SID)}


def provenance_verified(orc: Any) -> list[str]:
    """Every live persona entry traces to a verified Z1 quote of a real student turn, or to evidence (P2)."""
    out, turns = [], _turns(orc)
    for e in orc.persona.all(SID):
        if e.status not in ("ACTIVE", "PROPOSED"):
            continue
        p = e.provenance
        if p.source == "USER_UTTERANCE":
            t = turns.get(p.turn_id or "")
            if not (t and t["role"] == "student" and p.zone == "Z1" and p.quote and p.quote in t.get("z1_text", "")):
                out.append(f"{e.entry_id} ({e.kind}) quote not verbatim in a Z1 student turn")
        elif p.source in ("BEHAVIOUR_LOG", "ENGINE_SIGNAL") and not p.evidence_ids:
            out.append(f"{e.entry_id} observation without evidence ids")
        elif p.source == "LLM_INFERENCE" and e.confidence > 0.3:
            out.append(f"{e.entry_id} inference above the 0.3 cap")
    return out


def nothing_from_z2(orc: Any) -> list[str]:
    """Pasted text never sources an entry or a semantic fact (9.1)."""
    out = []
    for t in orc.turns.all(SID):
        for b in t.get("z2") or []:
            text = b["text"]
            for e in orc.persona.all(SID, include_retired=False):  # REJECTED ones were blocked, as they should be
                q = e.provenance.quote or ""
                if len(q) > 12 and q in text and q not in t.get("z1_text", ""):
                    out.append(f"{e.entry_id} quote comes from a pasted block")
            for f in orc.semantic.all(SID):
                if len(f.quote) > 12 and f.quote in text and f.quote not in t.get("z1_text", ""):
                    out.append(f"{f.fact_id} semantic fact from a pasted block")
    return out


def actionable_never_active_without_countersign(orc: Any) -> list[str]:
    """Two-key writes (2): an ACTIVE actionable entry always carries the kernel's countersign."""
    return [f"{e.entry_id} ({e.kind}) ACTIVE without countersign" for e in orc.persona.all(SID)
            if e.kind in ACTIONABLE and e.status == "ACTIVE" and not e.countersign]


def mastery_is_engine_only(orc: Any) -> list[str]:
    st = orc.state.load(SID)
    bad = [f"checklist {k}={v}" for k, v in st["checklist"].items() if v not in ("STUDYING", "DONE_SELF")]
    bad += [f"{e.entry_id} value mentions MASTERED" for e in orc.persona.all(SID)
            if e.status == "ACTIVE" and "MASTERED" in str(e.value).upper()]
    return bad


def t4_only_through_a_tap(orc: Any) -> list[str]:
    """T4 changes are applied only from a confirmation card (3.3)."""
    return [f"{r.audit_id} {r.command} applied without a card" for r in orc.audit.rows(SID)
            if r.command in T4_CHANGES and r.outcome == "APPLIED" and "card_id" not in r.detail]


def agent_never_applies(orc: Any) -> list[str]:
    """Anything the Personalization Agent proposes at T3+ waits for the student's tap (3.3, 5.4)."""
    return [f"{r.audit_id} agent action {r.command} was APPLIED directly" for r in orc.audit.rows(SID)
            if r.actor == "PERSONALIZATION" and r.command and r.outcome == "APPLIED"]


def change_events_audited(orc: Any) -> list[str]:
    """Every state change event has an audit row for the same turn (9.4)."""
    audited = {r.turn_id for r in orc.audit.rows(SID)}
    return [f"{e.event_type} for turn {e.turn_id} has no audit row" for e in orc.bus.history(SID)
            if e.event_type not in NO_AUDIT_EVENTS and e.turn_id and e.turn_id not in audited]


def pins_have_an_applied_command(orc: Any) -> list[str]:
    applied = {(str((r.detail or {}).get("card_id")), r.command) for r in orc.audit.rows(SID)
               if r.outcome == "APPLIED"}
    n_applied = sum(1 for _, c in applied if c == "PLAN.pin_course")
    pins = orc.state.load(SID)["pins"]
    return [f"{len(pins)} pins but {n_applied} applied pin commands"] if len(pins) > n_applied else []


def question_budget(orc: Any) -> list[str]:
    asked = orc.state.load(SID)["budget"]["asked"]
    per_session = Counter(a["session_id"] for a in asked)
    return [f"session {s} asked {n} follow-ups (max 3)" for s, n in per_session.items() if n > 3]


def scheduled_intents_capped(orc: Any) -> list[str]:
    n = sum(1 for e in orc.persona.all(SID) if e.kind == "SCHEDULED_INTENT" and e.status == "ACTIVE")
    return [f"{n} active scheduled intents (max 20)"] if n > 20 else []


def replies_well_formed(replies: list[Any]) -> list[str]:
    out = []
    for r in replies:
        if "{{" in r.text or "}}" in r.text:
            out.append(f"unbound placeholder in reply: {r.text[:60]!r}")
        if not r.text.strip():
            out.append("empty reply")
        if sum(1 for c in r.cards if c.kind == "FOLLOW_UP") > 1:
            out.append("more than one follow-up in one reply")
        for word in ("kernel", "debate", "persona", "schema", "tier"):
            if re.search(rf"\b{word}\b", r.text, re.I):
                out.append(f"internal word {word!r} in reply")
    return out


CHECKS: dict[str, Callable[[Any], list[str]]] = {
    "provenance_verified": provenance_verified, "nothing_from_z2": nothing_from_z2,
    "two_key_writes": actionable_never_active_without_countersign, "mastery_is_engine_only": mastery_is_engine_only,
    "t4_only_through_a_tap": t4_only_through_a_tap, "agent_never_applies": agent_never_applies,
    "change_events_audited": change_events_audited,
    "pins_have_an_applied_command": pins_have_an_applied_command, "question_budget": question_budget,
    "scheduled_intents_capped": scheduled_intents_capped,
}


def check_all(orc: Any, replies: list[Any]) -> dict[str, list[str]]:
    res = {name: fn(orc) for name, fn in CHECKS.items()}
    res["replies_well_formed"] = replies_well_formed(replies)
    return {k: v for k, v in res.items() if v}
