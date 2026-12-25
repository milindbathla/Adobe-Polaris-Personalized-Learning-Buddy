"""The reply check, follow-up chips and the "Based on" line (the model's judgement is scripted here)."""
from __future__ import annotations

import json

from .conftest import call, says, tools

SES = "s_web_aaaaaa"
OK = lambda *ups: says(json.dumps({"verdict": "ok", "problem": "", "follow_ups": list(ups)}))  # noqa: E731
FIX = lambda why: says(json.dumps({"verdict": "fix", "problem": why, "follow_ups": []}))  # noqa: E731
READ = [tools(call("load_skill", {"name": "plan"})), tools(call("recommendation.get_record", {}))]


def test_follow_ups_become_a_card_and_citations_name_what_was_read(make_agent):
    agent, gw, mb, sb, _ = make_agent(READ + [says("Your CPI is 7.8.")], sub=[OK("What is my plan this week?")])
    r = agent.handle_turn("S1", SES, "what's my CPI?")
    assert r["text"] == "Your CPI is 7.8."
    (card,) = r["cards"]
    assert card["kind"] == "FOLLOW_UP" and card["options"][0]["label"] == "What is my plan this week?"
    assert r["citations"] == [{"id": "recommendation.get_record", "source": "Your plan"}]
    # the reviewer saw the tool result, inside a DATA block
    seen = sb.calls[0]["messages"][1]["content"]
    assert "recommendation.get_record" in seen and "7.8" in seen and "DRAFT REPLY:\nDATA" in seen


def test_tapping_a_follow_up_is_the_students_next_message(make_agent):
    agent, *_ = make_agent(READ + [says("Your CPI is 7.8."), says("Here is your week.")], sub=[OK("my week?")])
    r = agent.handle_turn("S1", SES, "cpi?")
    c = r["cards"][0]
    r2 = agent.respond_card("S1", SES, c["card_id"], c["options"][0]["option_id"])
    assert r2["text"] == "Here is your week."
    assert "my week?" in [m["text"] for m in agent.store.session_messages("S1", SES, roles=("student",))]


def test_a_failed_check_sends_the_agent_back_once(make_agent):
    agent, gw, mb, sb, _ = make_agent(
        READ + [says("Your CPI is 9.1."), tools(call("recommendation.get_record", {}, "c2")), says("Your CPI is 7.8.")],
        sub=[FIX("CPI 9.1 is not in the tool result; it says 7.8"), OK()])
    r = agent.handle_turn("S1", SES, "cpi?")
    assert r["text"] == "Your CPI is 7.8." and r["cards"] == []
    note = " ".join(str(m["content"]) for m in mb.calls[-1]["messages"])
    assert "REVIEWER NOTE" in note and "9.1 is not in the tool result" in note


def test_the_fix_happens_only_once(make_agent):
    agent, gw, mb, sb, _ = make_agent(READ + [says("bad"), says("still bad")], sub=[FIX("x"), FIX("y")])
    r = agent.handle_turn("S1", SES, "cpi?")
    assert r["text"] == "still bad" and len(sb.calls) == 2


def test_an_unreadable_review_never_blocks_the_reply(make_agent):
    agent, *_ = make_agent(READ + [says("Your CPI is 7.8.")], sub=[says("not json")])
    r = agent.handle_turn("S1", SES, "cpi?")
    assert r["text"] == "Your CPI is 7.8." and r["cards"] == []


def test_a_waiting_confirm_card_gets_no_follow_up_chips(make_agent):
    pin = [tools(call("load_skill", {"name": "plan-change"})),
           tools(call("recommendation.set_pins", {"pins": [{"code": "CHE331", "term": "2027-ODD"}]})),
           says("The card locks CHE331.")]
    agent, *_ = make_agent(pin, sub=[OK("anything else?")])
    r = agent.handle_turn("S1", SES, "lock CHE331 in 2027-ODD")
    assert [c["kind"] for c in r["cards"]] == ["CONFIRM"]
    assert all(c["id"] != "recommendation.set_pins" for c in r["citations"])  # a proposal is not a source
