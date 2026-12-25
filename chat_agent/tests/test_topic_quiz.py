"""D132 in the chat: a quiz or a booked test on one course topic goes through quiz.plan_topic, whose prerequisite
rule is code. The model only passes words and relays the student's answer; the gateway is faked here (the rule
itself is tested in agent_gateway/tests/test_quiz_tools.py)."""
from __future__ import annotations

from typing import Any

import pytest

from .conftest import SPECS, FakeGateway, call, obj, says, tools

S, A, I, B = {"type": "string"}, {"type": "array"}, {"type": "integer"}, {"type": "boolean"}
SID = {"student_id": S}
QUIZ_SPECS = {
    "quiz.plan_topic": {"parameters": obj({**SID, "query": S, "topic_ids": A}, ["student_id"]), "mutates": False},
    "quiz.add_topic_quiz": {"parameters": obj({**SID, "asked_topic_ids": A, "topic_id": S},
                                                ["student_id", "asked_topic_ids", "topic_id"]), "mutates": True},
    "calendar.book_test": {"parameters": obj({**SID, "asked_topic_ids": A, "topic_id": S, "start": S, "minutes": I,
                                              "dry_run": B}, ["student_id", "asked_topic_ids", "topic_id", "start"]),
                           "mutates": True},
}
for _n, _s in QUIZ_SPECS.items():
    _s.update(name=_n, description=f"{_n} (test)", slow=False)

BERN = {"topic_id": "t_bern", "title": "Bernoulli", "course_code": "CHE213", "skill_id": "sk_fluid",
        "syllabus_topic": "Bernoulli", "ready_items": 0}
PIPE = {**BERN, "topic_id": "t_pipe", "title": "Pipe Flow", "syllabus_topic": "Pipe Flow"}
ASK = "Pipe Flow builds on Bernoulli, which you haven't mastered yet. Start with Bernoulli first?"
SES = "s_web_aaaaaa"


class QuizGateway(FakeGateway):
    def __init__(self):
        super().__init__()
        self.handlers.update({
            "quiz.plan_topic": lambda a: {"status": "ASK", "ask": ASK, "asked_topic_ids": ["t_pipe"],
                                          "target_if_yes": BERN, "target_if_no": PIPE},
            "quiz.add_topic_quiz": lambda a: {"status": "ADDED", "assignment_id": "asg_1",
                                              "where": "Workbook > Quizzes"},
            "calendar.book_test": self._book,
        })

    @staticmethod
    def _book(a: dict[str, Any]) -> dict[str, Any]:
        if a["topic_id"] not in ("t_bern", "t_pipe"):
            raise _Refused("NOT_PLANNED", f"{a['topic_id']} is not what the plan allows")
        if a.get("dry_run"):
            return {"dry_run": True, "topic": BERN, "event": {"title": "Test: Bernoulli"}, "conflicts": []}
        return {"data": {"event_id": "evt_test_1", "event": {"title": "Test: Bernoulli", "start": a["start"],
                                                             "end": "2026-12-11T18:30:00+05:30"}},
                "topic": BERN, "questions": {"ready": 0, "job_id": "job-1"}}

    def tool_specs(self) -> dict[str, dict[str, Any]]:
        return {**SPECS, **QUIZ_SPECS}


class _Refused(Exception):
    def __init__(self, code: str, msg: str):
        super().__init__(msg)
        self.code = code


def test_a_quiz_asks_the_prerequisite_question_then_adds_on_the_answer(make_agent):
    agent, gw, *_ = make_agent([
        tools(call("load_skill", {"name": "quiz"})),
        tools(call("quiz.plan_topic", {"query": "pipe flow"})), says(ASK),
        tools(call("quiz.add_topic_quiz", {"asked_topic_ids": ["t_pipe"], "topic_id": "t_bern"})), says("Q1 ...")],
        gw=QuizGateway())
    r = agent.handle_turn("S1", SES, "quiz me on pipe flow")
    assert gw.called("quiz.plan_topic")[0]["query"] == "pipe flow" and r["cards"] == []
    assert gw.called("quiz.add_topic_quiz") == []                       # nothing is added before the answer
    r = agent.handle_turn("S1", SES, "yes")
    (added,) = gw.called("quiz.add_topic_quiz")
    assert added == {"student_id": "S1", "asked_topic_ids": ["t_pipe"], "topic_id": "t_bern"}
    assert r["cards"] == []                                               # asked for: no card


def test_the_chat_cannot_start_a_quiz_around_the_plan(make_agent):
    """assessment.start_session is not reachable from the chat, whatever the model or a skill says."""
    from chat_agent import catalog
    agent, gw, *_ = make_agent([
        tools(call("load_skill", {"name": "quiz"})),
        tools(call("assessment.start_session", {"assessment_type": "quiz", "item_ids": ["i1"]})), says("ok")],
        gw=QuizGateway())
    agent.handle_turn("S1", SES, "quiz me")
    assert gw.called("assessment.start_session") == []
    assert "assessment.start_session" in catalog.CHAT_FORBIDDEN
    for name in ("assessment.start_session", "quiz.start_topic_quiz", "assessment.next_item"):
        assert name in catalog.CHAT_FORBIDDEN and name not in agent.skills.get("quiz").tools   # no quiz in the chat


BOOK = {"asked_topic_ids": ["t_pipe"], "topic_id": "t_bern", "start": "2026-12-11T18:00:00+05:30", "minutes": 30}


def test_a_test_is_booked_on_a_card_after_the_plan_and_undo_cancels_it(make_agent):
    agent, gw, *_ = make_agent([
        tools(call("load_skill", {"name": "calendar-change"})),
        tools(call("quiz.plan_topic", {"query": "pipe flow"})), says(ASK),
        tools(call("calendar.book_test", BOOK)), says("The card books it.")], gw=QuizGateway())
    agent.handle_turn("S1", SES, "test me on pipe flow on Friday at 6")
    r = agent.handle_turn("S1", SES, "yes, bernoulli first")
    (card,) = r["cards"]
    assert card["title"] == "Book a test" and "Test on Bernoulli (CHE213)" in card["summary_lines"]
    assert all(a.get("dry_run") for a in gw.called("calendar.book_test"))  # checked, nothing booked yet
    r2 = agent.respond_card("S1", SES, card["card_id"], "APPLY")
    booked = [a for a in gw.called("calendar.book_test") if not a.get("dry_run")]
    assert len(booked) == 1 and booked[0]["topic_id"] == "t_bern" and "Bernoulli booked" in r2["text"]
    assert gw.called("recommendation.replan")[-1]["event"] == "calendar.changed"   # the week is re-planned
    undo = r2["cards"][0]
    agent.respond_card("S1", SES, undo["card_id"], "UNDO")
    assert gw.called("calendar.user_edit")[-1]["payload"] == {"action": "CANCEL", "event_id": "evt_test_1"}


def test_a_test_on_a_topic_the_plan_does_not_allow_gets_no_card(make_agent):
    agent, gw, *_ = make_agent([
        tools(call("load_skill", {"name": "calendar-change"})),
        tools(call("calendar.book_test", {**BOOK, "topic_id": "t_other"})), says("can't")], gw=QuizGateway())
    r = agent.handle_turn("S1", SES, "book a test on something else")
    assert r["cards"] == [] and not [a for a in gw.called("calendar.book_test") if not a.get("dry_run")]


@pytest.mark.parametrize("planned, expected", [
    ({"status": "ASK", "ask": ASK, "asked_topic_ids": ["t_pipe"], "target_if_yes": BERN, "target_if_no": PIPE},
     ["t_bern", "t_pipe"]),
    ({"status": "CHOOSE", "choices": [{**BERN, "course_title": "Fluids"}, {**PIPE, "course_title": "Fluids"}]},
     ['"number": 1', '"number": 2', "t_bern", "t_pipe"]),
])
def test_the_next_turn_sees_what_the_student_is_answering(make_agent, planned, expected):
    """Earlier tool results are not resent, so "yes" or "1" had no topic id to act on."""
    gw = QuizGateway()
    gw.handlers["quiz.plan_topic"] = lambda a: planned
    agent, _, model, *_ = make_agent([
        tools(call("load_skill", {"name": "quiz"})), tools(call("quiz.plan_topic", {"query": "pipe flow"})),
        says("Which one?"), says("ok"), says("ok")], gw=gw)
    agent.handle_turn("S1", SES, "quiz me on pipe flow")
    agent.handle_turn("S1", SES, "1")
    now = model.calls[-1]["messages"][-1]["content"]
    assert all(x in now for x in expected)


def test_an_added_quiz_closes_the_open_choice(make_agent):
    agent, _, model, *_ = make_agent([
        tools(call("load_skill", {"name": "quiz"})), tools(call("quiz.plan_topic", {"query": "pipe flow"})),
        says(ASK), tools(call("quiz.add_topic_quiz", {"asked_topic_ids": ["t_pipe"], "topic_id": "t_bern"})),
        says("Q1"), says("ok")], gw=QuizGateway())
    for words in ("quiz me on pipe flow", "yes", "B"):
        agent.handle_turn("S1", SES, words)
    assert "THE QUIZ CHOICE" not in model.calls[-1]["messages"][-1]["content"]
