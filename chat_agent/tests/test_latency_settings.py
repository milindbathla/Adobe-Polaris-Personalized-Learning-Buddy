"""D183: the latency and token settings are tunable: routing, review mode, last-step note, prefetch list."""
from __future__ import annotations

import json

from chat_agent.config import Settings

from .conftest import call, says, tools
from .test_guard_and_memory import guard

SES = "s_web_aaaaaa"
OK = says(json.dumps({"verdict": "ok", "problem": "", "follow_ups": []}))
READ = [tools(call("load_skill", {"name": "plan"})), tools(call("recommendation.get_record", {}))]


def test_settings_come_from_the_environment(monkeypatch):
    assert Settings.from_env().max_steps == 5 and Settings.from_env().review_mode == "reads"
    for k, v in {"CHAT_MAX_STEPS": "4", "CHAT_ROUTING": "0", "CHAT_REVIEW": "OFF", "CHAT_PREFETCH": "record, week",
                 "CHAT_LAST_STEP_NOTE": "0", "CHAT_SIMPLE_MODEL": "openai/gpt-5-mini"}.items():
        monkeypatch.setenv(k, v)
    s = Settings.from_env()
    assert (s.max_steps, s.routing, s.review_mode, s.prefetch, s.last_step_note) == (4, False, "off", ("record", "week"),
                                                                                    False)
    assert s.simple and s.simple.model == "openai/gpt-5-mini"


def test_by_default_a_read_turn_is_checked_and_a_card_turn_is_not(make_agent):
    agent, _, _, sb, _ = make_agent(READ + [says("Your CPI is 7.8.")], sub=[OK], cfg={"review_mode": "reads"})
    agent.handle_turn("S1", SES, "cpi?")
    assert len(sb.calls) == 1                                       # facts were read: checked (chips come with it)
    pin = [tools(call("recommendation.set_pins", {"pins": [{"code": "CHE331", "term": "2027-ODD"}]})),
           tools(call("recommendation.set_pins", {"pins": [{"code": "CHE331", "term": "2027-ODD"}]}, "c2")),
           says("The card locks CHE331.")]
    agent, _, _, sb, _ = make_agent(pin, cfg={"review_mode": "reads"})
    r = agent.handle_turn("S1", SES, "lock CHE331")
    assert r["cards"] and sb.calls == []                            # a card turn is not held up by a check


def test_writes_mode_checks_only_a_card_turn(make_agent):
    agent, _, _, sb, _ = make_agent(READ + [says("Your CPI is 7.8.")], cfg={"review_mode": "writes", "follow_ups": False})
    agent.handle_turn("S1", SES, "cpi?")
    assert sb.calls == []                                           # a read-only turn is not reviewed


def test_review_can_be_turned_on_for_every_tool_turn_or_off(make_agent):
    agent, _, _, sb, _ = make_agent(READ + [says("Your CPI is 7.8.")], sub=[OK], cfg={"review_mode": "tools"})
    agent.handle_turn("S1", SES, "cpi?")
    assert len(sb.calls) == 1
    agent, _, _, sb, _ = make_agent(READ + [says("Your CPI is 7.8.")], cfg={"review_mode": "off", "follow_ups": False})
    agent.handle_turn("S1", SES, "cpi?")
    assert sb.calls == []


def test_a_simple_turn_goes_to_the_simple_model_and_others_stay_on_main(make_agent):
    agent, _, mb, sb, _ = make_agent([], sub=[says("Hello!")], guard=guard(simple=True))
    assert agent.handle_turn("S1", SES, "hi")["text"] == "Hello!" and mb.calls == [] and len(sb.calls) == 1
    agent, _, mb, sb, _ = make_agent([says("On main.")], sub=[], guard=guard(simple=False))
    assert agent.handle_turn("S1", SES, "plan my term")["text"] == "On main." and sb.calls == []
    agent, _, mb, sb, _ = make_agent([says("On main.")], sub=[], guard=guard(simple=True), cfg={"routing": False})
    assert agent.handle_turn("S1", SES, "hi")["text"] == "On main." and sb.calls == []


def test_the_last_allowed_step_is_told_to_answer(make_agent):
    agent, _, mb, *_ = make_agent([tools(call("load_skill", {"name": "plan"})), says("Here you go.")],
                                  cfg={"max_steps": 2})
    agent.handle_turn("S1", SES, "hi")
    assert "LAST STEP" not in str(mb.calls[0]["messages"]) and "LAST STEP" in mb.calls[1]["messages"][-1]["content"]
    agent, _, mb, *_ = make_agent([says("ok")], cfg={"max_steps": 2, "last_step_note": False})
    agent.handle_turn("S1", SES, "hi")
    assert "LAST STEP" not in str(mb.calls[0]["messages"])


def test_only_the_listed_reads_are_prefetched(make_agent):
    agent, gw, *_ = make_agent([says("ok")], cfg={"prefetch": ("record",)})
    agent.handle_turn("S1", SES, "hi")
    names = {c[0] for c in gw.calls}
    assert "recommendation.get_record" in names and "calendar.query" not in names
