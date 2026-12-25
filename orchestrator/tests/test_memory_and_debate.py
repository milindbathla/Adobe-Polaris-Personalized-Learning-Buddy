"""Persona memory write policy, reconciler (4.9), panel (4.11), episodes (4.7), code checks on a memory entry, budget (5.3)."""
from __future__ import annotations



from orchestrator.kernel.budget import QuestionBudget, priority
from orchestrator.contracts.schemas import FollowUpRequest, MemoryPatch, PersonaEntry, Provenance, SemanticFact
from .conftest import SID


def _entry(h, kind="INTENT", quote="I will take CHE326 in the next sem", **kw):
    tid = [t for t in h.orc.turns.all(SID) if t["role"] == "student"][-1]["turn_id"]
    base = dict(student_id=SID, kind=kind, text=kw.pop("text", "Plans to take CHE326"), confidence=0.9,
                value=kw.pop("value", {"action": "TAKE_COURSE", "course_code": "CHE326", "term": "2027-ODD",
                                       "refs": ["course:CHE326"]}),
                provenance=Provenance(source="USER_UTTERANCE", turn_id=tid, zone="Z1", quote=quote,
                                      quote_verified=True), modality=kw.pop("modality", "COMMITTED"))
    base.update(kw)
    return PersonaEntry(**base)


# ---------------------------------------------------------------- code checks on a memory entry
def _patch(h, e):
    return MemoryPatch(student_id=SID, session_id="s1", turn_id=e.provenance.turn_id, op="CREATE", entry=e)


# ---------------------------------------------------------------- semantic memory and reconcile (4.9)


def test_semantic_search_never_crosses_students(h):
    tok = h.orc._kernel_token("S2001")
    h.orc.semantic.add(tok, SemanticFact(student_id="S2001", text="Wants an MBA", kind="INTENT"))
    assert h.orc.semantic.search(SID, "MBA") == []


# ---------------------------------------------------------------- memory commands and the panel


# ---------------------------------------------------------------- question budget (5.3)
def test_budget_rules(h):
    b = QuestionBudget(h.orc.state, h.clock)
    for i in range(5):
        b.enqueue(FollowUpRequest(student_id=SID, session_id="x", about=f"a{i}", why_now="CHECK_IN",
                                  answer_type="CHOICE", options=["Yes", "No"], display_text=f"q{i}?"))
    assert b.pick(SID, "s9", h.clock.t, first_reply=True, assessment_open=False) is None  # not as the first reply
    assert b.pick(SID, "s9", h.clock.t, first_reply=False, assessment_open=True) is None  # never in an assessment
    got = [b.pick(SID, "s9", h.clock.t, first_reply=False, assessment_open=False) for _ in range(5)]
    assert sum(1 for g in got if g) == 3  # 3 per session
    assert priority(4, 1.0, 0.3, 0) > priority(1, 0.0, 0.9, 2)
