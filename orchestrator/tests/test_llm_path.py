"""The LLM path with a scripted backend: the agent's tool calls and its own reply, the JSON layers (main 11.1). The
ESC201 trace is replayed with CHE326, the course this KB has."""
from __future__ import annotations


from orchestrator.llm.client import ScriptedBackend, StructuredLLM, repair_json, strict_schema
from pydantic import BaseModel

from orchestrator.contracts.schemas import Recall

from .conftest import parsed
TURN = "I will take CHE326 in the next sem"
STATEMENT = parsed("update_memory", action="remember", kind="INTENT", text="take CHE326",
                   course="CHE326", term="2027-ODD")
DRAFT = {"content": "Noted: CHE326 fits next semester. Want me to lock it in?"}
EXTRACT = {"facts": [{"text": "Plans to take CHE326 next semester", "kind": "INTENT", "quote": TURN,
                      "modality": "COMMITTED", "subject_key": "course:che326", "term": "2027-ODD"}]}


def test_cache_makes_reruns_repeatable():
    be = ScriptedBackend({"x": [{"text": "a"}, {"text": "b"}]})
    llm = StructuredLLM(be)
    llm.prompts._cache["SP-T"] = ("sys\nDATA\nX: {{v}}\nEND DATA", "v1-test")
    class Text(BaseModel):
        text: str

    a, _ = llm.call("x", "SP-T", {"v": 1}, Text)
    b, _ = llm.call("x", "SP-T", {"v": 1}, Text)
    assert a.text == b.text == "a" and len(be.calls) == 1


def test_strict_schema_closes_every_object():
    sch = strict_schema(Recall)
    defs = sch.get("$defs", {})
    for d in list(defs.values()) + [sch]:
        if d.get("type") == "object":
            assert d["additionalProperties"] is False and set(d["required"]) == set(d["properties"])


def test_repair_json_handles_fences_and_commas():
    assert repair_json('```json\n{"a": [1, 2,],}\n```') == {"a": [1, 2]}
    assert repair_json("Sure! {'a': 1}")["a"] == 1


