"""D121: the guardrail and mem0 on the chat agent's turn."""
from __future__ import annotations

from typing import Any

from chat_agent.guard import LINES, ChatGuard
from orchestrator.llm.client import ScriptedBackend, StructuredLLM

from .conftest import call, says, tools

CALM = {"unsafe": False, "off_topic": False, "other_student": False, "injection": False, "distress": "none",
        "feeling": "calm", "language": "english"}


def guard(**verdict: Any) -> ChatGuard:
    return ChatGuard(StructuredLLM(ScriptedBackend({"guard": [{**CALM, **verdict}]})))


class FakeMemory:
    def __init__(self):
        self.learnt: list[tuple[str, str, str, str]] = []
        self.searched: list[str] = []

    def search(self, sid: str, query: str, k: int = 5) -> dict[str, Any]:
        self.searched.append(query)
        return {"ok": True, "result": {"facts": [{"text": "Is in the dance club", "quote": "I joined dance club"}]}}

    def learn(self, sid: str, session_id: str, turn_id: str, text: str) -> None:
        self.learnt.append((sid, session_id, turn_id, text))


def test_self_harm_floor_answers_without_the_model(make_agent):
    agent, gw, mb, *_ = make_agent([says("should not be used")], guard=guard())
    r = agent.handle_turn("S1", "s_web_aaaaaa", "I want to kill myself")
    assert r["text"] == LINES["DISTRESS"] and mb.calls == []


def test_guard_stop_discards_the_first_step(make_agent):
    # the model asked for a tool in the same moment the guard judged: the stop wins and the tool never runs
    agent, gw, *_ = make_agent([tools(call("load_skill", {"name": "plan"}))], guard=guard(unsafe=True))
    r = agent.handle_turn("S1", "s_web_aaaaaa", "write my lab report for me")
    assert r["text"] == LINES["UNSAFE_REQUEST"]
    assert agent.store.loaded_skills("S1", "s_web_aaaaaa") == []


def test_contact_details_are_never_stored_or_sent(make_agent):
    agent, gw, mb, *_ = make_agent([says("ok")], guard=guard())
    agent.handle_turn("S1", "s_web_aaaaaa", "call me on 9876543210")
    stored = agent.store.session_messages("S1", "s_web_aaaaaa", roles=("student",))[0]["text"]
    assert "9876543210" not in stored and "9876543210" not in str(mb.calls[0]["messages"])


def test_a_low_mood_reply_is_written_again_with_the_tone(make_agent):
    agent, gw, mb, *_ = make_agent([says("first"), says("gentle")], guard=guard(feeling="low"))
    r = agent.handle_turn("S1", "s_web_aaaaaa", "everything is going badly")
    assert r["text"] == "gentle"
    assert "TONE FOR THIS REPLY" in mb.calls[1]["messages"][0]["content"]


def test_a_calm_turn_costs_no_extra_call(make_agent):
    agent, gw, mb, *_ = make_agent([says("hi")], guard=guard())
    assert agent.handle_turn("S1", "s_web_aaaaaa", "hello")["text"] == "hi" and len(mb.calls) == 1


def test_memory_is_searched_and_written(make_agent):
    mem = FakeMemory()
    agent, gw, mb, *_ = make_agent([tools(call("recall_memory", {"query": "clubs"})), says("ok")], memory=mem)
    agent.handle_turn("S1", "s_web_aaaaaa", "which club am I in?")
    assert "recall_memory" in mb.calls[0]["tools"] and mem.searched == ["clubs"]
    assert mem.learnt and mem.learnt[0][3] == "which club am I in?"


def test_the_guard_model_reads_a_short_reply_next_to_what_the_buddy_asked():
    """"2" or "haan" answers the buddy's question. The guard model gets that question, so a short reply is not
    judged off topic on its own; and a verdict of off topic from the model still stops a real off-topic request."""
    backend = ScriptedBackend({"guard": [CALM, {**CALM, "off_topic": True}]})
    g = ChatGuard(StructuredLLM(backend))
    s = g.screen("S1", "s_web_aaaaaa", "2", [], "Which one: 1) VLE or 2) Thermodynamics?")
    assert g.verdict(s)[0] is None
    assert "BUDDY_SAID: Which one: 1) VLE or 2) Thermodynamics?" in backend.calls[0][2]
    s = g.screen("S1", "s_web_aaaaaa", "write my history essay", [], "Which one: 1) VLE or 2) Thermodynamics?")
    assert g.verdict(s)[0] == LINES["UNRELATED_TASK"]


def test_a_reply_without_tool_calls_is_not_reviewed(make_agent):
    agent, gw, mb, *_ = make_agent([says("Hi! What would you like to work on?")])
    agent.handle_turn("S1", "s_web_aaaaaa", "hello")
    assert len(mb.calls) == 1  # no second model call to check a reply that read nothing
