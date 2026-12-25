"""D134: knowledge questions in the chat. The knowledge search runs in code before the first model call, earlier
answers' entities are passed back by code for follow-ups, and the reply's course codes and ids are checked against
what the turn read."""
from __future__ import annotations

from typing import Any

from .conftest import SPECS, FakeGateway, call, obj, says, tools

S = {"type": "string"}
KSPEC = {"name": "knowledge.answer", "description": "knowledge (test)", "slow": False, "mutates": False,
         "parameters": obj({"student_id": S, "question": S, "subjects": {"type": "array"}, "ask_type": S,
                            "interests": {"type": "array"}, "turn_text": S, "now": S}, ["student_id", "question"])}

SQL = {"ask_type": "WHO_TEACHES", "plan": "who_teaches", "lead": "2 courses teach SQL:",
       "facts": [{"text": "CS315 Principles of Database Systems.", "ref": "course:CS315", "type": "course"},
                 {"text": "CS698X Data Systems.", "ref": "course:CS698X", "type": "course"}]}


class KnowledgeGateway(FakeGateway):
    def __init__(self, answer: Any = None):
        super().__init__()
        self.handlers["knowledge.answer"] = answer or (lambda a: SQL)

    def tool_specs(self) -> dict[str, dict[str, Any]]:
        return {**SPECS, "knowledge.answer": KSPEC}


def _user_text(mb, i=0) -> str:
    return mb.calls[i]["messages"][-1]["content"]


def test_a_knowledge_question_is_answered_by_the_model_calling_the_tool(make_agent):
    gw = KnowledgeGateway()
    agent, gw, mb, *_ = make_agent([tools(call("knowledge.answer", {"question": "which courses teach sql?",
                                                                     "ask_type": "WHO_TEACHES"})),
                                    says("2 courses teach SQL: CS315 and CS698X.")], gw=gw)
    out = agent.handle_turn("S1", "s_web_aaaaaa", "which courses teach sql?")
    asked = gw.called("knowledge.answer")[0]
    assert asked["student_id"] == "S1" and asked["turn_text"] == "which courses teach sql?"
    assert "prefetch" not in asked and "KNOWLEDGE FOUND" not in _user_text(mb)  # nothing is looked up for the model
    assert len(mb.calls) == 2 and out["text"].startswith("2 courses teach SQL")
    assert "knowledge__answer" in mb.calls[0]["tools"]  # without loading a skill


def test_a_follow_up_is_rewritten_by_the_model_with_the_exact_name(make_agent):
    """No code reads "the second one": the model sees the earlier answer and asks with the course it means."""
    gw = KnowledgeGateway()
    agent, gw, mb, *_ = make_agent([tools(call("knowledge.answer", {"question": "which courses teach sql?"})), says("CS315 and CS698X."),
                                    tools(call("knowledge.answer", {"question": "prerequisites of CS698X"})),
                                    says("CS698X needs CS315.")], gw=gw)
    agent.handle_turn("S1", "s_web_aaaaaa", "which courses teach sql?")
    agent.handle_turn("S1", "s_web_aaaaaa", "the second one")
    asked = gw.called("knowledge.answer")[-1]
    assert asked["question"] == "prerequisites of CS698X" and "shown" not in asked
    assert "prefetch" not in asked and asked["turn_text"] == "the second one"


def test_a_made_up_course_code_is_dropped_by_code_without_a_second_model_call(make_agent):
    agent, gw, mb, *_ = make_agent([says("Take CHE999. Ask me anything else.")])
    out = agent.handle_turn("S1", "s_web_aaaaaa", "what should I take?")
    assert "CHE999" not in out["text"] and "Ask me anything else." in out["text"]
    assert len(mb.calls) == 1  # no retry


def test_codes_the_turn_read_pass_the_check(make_agent):
    agent, gw, mb, *_ = make_agent([tools(call("load_skill", {"name": "plan"})),
                                    tools(call("recommendation.catalogue", {"what": "courses"})),
                                    says("CHE331 and CS330 are in the catalogue; you asked about CHE211.")])
    out = agent.handle_turn("S1", "s_web_aaaaaa", "is CHE211 there?")
    assert len(mb.calls) == 3 and "CS330" in out["text"]  # no retry


# ---------------------------------------------------------------- D135: answers the database does not back
def _unbacked(general_ok: bool):
    res = {"ask_type": "DESCRIBE", "plan": "describe", "lead": "", "facts": [], "backed": False,
           "general_ok": general_ok, "empty": "NOT_IN_KB", "empty_text": "I don't have that in my data."}
    return lambda a: res


def test_a_database_specific_question_without_data_gets_only_the_strict_line(make_agent):
    agent, gw, mb, *_ = make_agent([tools(call("knowledge.answer", {"question": "is CHE999 offered in the odd semester?"})),
                                    says("CHE999 is offered in the odd semester and has 9 credits.")],
                                   gw=KnowledgeGateway(_unbacked(False)))
    out = agent.handle_turn("S1", "s_web_aaaaaa", "is CHE999 offered in the odd semester?")
    assert out["text"] == "Our database doesn't have this. I don't have that in my data."
    assert "9 credits" not in out["text"]  # the model's guess never reaches the student


def test_a_general_question_without_data_gets_a_labelled_general_answer(make_agent):
    agent, gw, mb, *_ = make_agent([tools(call("knowledge.answer", {"question": "what is entropy?", "general": True})),
                                    says("Entropy measures how spread out energy is in a system.")],
                                   gw=KnowledgeGateway(_unbacked(True)))
    out = agent.handle_turn("S1", "s_web_aaaaaa", "tell me about entropy")
    assert out["text"].startswith("Our database doesn't have this, so here is a general explanation")
    assert "Entropy measures" in out["text"]


def test_a_backed_answer_carries_no_label(make_agent):
    agent, gw, mb, *_ = make_agent([tools(call("knowledge.answer", {"question": "which courses teach sql?"})),
                                    says("2 courses teach SQL: CS315 and CS698X.")], gw=KnowledgeGateway())
    out = agent.handle_turn("S1", "s_web_aaaaaa", "which courses teach sql?")
    assert out["text"] == "2 courses teach SQL: CS315 and CS698X."


def test_reply_markdown_is_made_plain_for_the_web_chat():
    """D137: the web shows chat text as typed, so markdown marks would show."""
    from chat_agent.agent import plain_text
    md = "## Electives\n**CS771** Intro to ML is an `OE` for you.\n* CHE657 (DE)\n- keep this\n__done__"
    assert plain_text(md) == "Electives\nCS771 Intro to ML is an OE for you.\n- CHE657 (DE)\n- keep this\ndone"
    assert plain_text("2 * 3 = 6, a_b_c") == "2 * 3 = 6, a_b_c"
