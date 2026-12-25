"""The turn trace (D141): tool calls with durations, review and memory steps, model calls through LiteLLM, and the
one-turn reader."""
from __future__ import annotations

import sys
import types

import psycopg

from chat_agent import trace
from .conftest import call, says, tools
from .test_reply_check import OK, READ

SES = "s_web_aaaaaa"


def test_a_turn_is_readable_from_its_trace(make_agent, db_url):
    agent, *_ = make_agent(READ + [says("Your CPI is 7.8.")], sub=[OK()])
    r = agent.handle_turn("S1", SES, "what's my CPI?")
    rows = trace.read_turn(db_url, r["turn_id"])
    kinds = [(x["kind"], x["name"]) for x in rows]
    assert ("review", "verdict") in kinds
    tool = [x for x in rows if x["tool_name"] == "recommendation.get_record"][0]
    assert tool["ms"] is not None and tool["tool_ok"]
    text = trace.render(rows)
    assert "tool recommendation.get_record" in text and "student: what's my CPI?" in text
    assert "assistant: Your CPI is 7.8." in text


def test_forget_erases_the_trace(make_agent, db_url):
    agent, *_ = make_agent([says("hi")], sub=[OK()])
    r = agent.handle_turn("S1", SES, "hello")
    agent.forget("S1")
    assert trace.read_turn(db_url, r["turn_id"]) == []


def test_litellm_calls_are_recorded_with_tokens_and_errors(db_url, monkeypatch):
    msg = types.SimpleNamespace(content="pong", tool_calls=[])
    resp = types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)],
                                 usage=types.SimpleNamespace(prompt_tokens=11, completion_tokens=3))

    def fake(**kw):
        if kw["model"] == "bad":
            raise TimeoutError("slow")
        return resp

    monkeypatch.setitem(sys.modules, "litellm", types.SimpleNamespace(completion=fake))
    trace.configure(db_url)
    trace.install_litellm()
    import litellm
    trace.bind("S1", SES, "t_x")
    with trace.purpose("review"):
        litellm.completion(model="m", messages=[{"role": "user", "content": "ping"}], api_key="SECRET")
    try:
        litellm.completion(model="bad", messages=[])
    except TimeoutError:
        pass
    with psycopg.connect(db_url) as c:
        rows = c.execute("SELECT name, purpose, ok, data::text FROM chat.trace WHERE turn_id = 't_x' ORDER BY trace_id").fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [("m", "review", True), ("bad", "main", False)]
    assert '"prompt": 11' in rows[0][3] and "pong" in rows[0][3] and "SECRET" not in rows[0][3]
    assert "TimeoutError: slow" in rows[1][3]
