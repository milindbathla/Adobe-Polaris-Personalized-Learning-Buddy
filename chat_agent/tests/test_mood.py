"""Mood tracking (chat_agent/mood/, guide section 4 and the mood fixtures of section 8). The guard model's reading is
scripted; what these tests check is what the code does with it."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

import psycopg
import pytest

from chat_agent.guard import ChatGuard
from chat_agent.mood import Mood
from orchestrator.llm.client import ScriptedBackend, StructuredLLM

from .conftest import call, says, tools

CALM = {"unsafe": False, "off_topic": False, "other_student": False, "injection": False, "distress": "none",
        "feeling": "calm", "language": "english", "mood_about": "", "mood_explicit": False}
SES = ["s_web_aaaaaa", "s_web_bbbbbb", "s_web_cccccc"]


def rushed(about: str = "timed mocks", explicit: bool = True, feeling: str = "anxious") -> dict[str, Any]:
    return {**CALM, "feeling": feeling, "mood_about": about, "mood_explicit": explicit}


class Switch:
    def __init__(self, on: bool = True):
        self.is_on, self.sets = on, []

    def on(self, sid: str) -> bool:
        return self.is_on

    def set(self, sid: str, on: bool) -> bool:
        self.is_on = on
        self.sets.append(on)
        return True


@pytest.fixture
def setup(make_agent, db_url):
    def build(verdicts: list[dict[str, Any]], replies: int = 8, on: bool = True):
        backend = ScriptedBackend({"guard": verdicts})
        agent, gw, mb, sb, clock = make_agent([says("ok")] * replies, guard=ChatGuard(StructuredLLM(backend)))
        agent.mood.switch = Switch(on)
        return agent, gw, clock, backend
    return build


def rows(agent, table: str = "report", sid: str = "S1") -> list[dict[str, Any]]:
    with psycopg.connect(agent.store.conninfo, autocommit=True, row_factory=psycopg.rows.dict_row) as c:
        return c.execute(f"SELECT * FROM mood.{table} WHERE student_id = %s ORDER BY 1", (sid,)).fetchall()


def say(agent, n: int, session: str, text: str | None = None) -> dict[str, Any]:
    return agent.handle_turn("S1", session, text or f"message {n} in {session}", msg_id=f"t{n}")


def offered(r: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in r["cards"] if c["card_id"].startswith("md_")]


def test_two_reports_in_one_chat_count_once_and_a_second_chat_makes_one_offer(setup):
    agent, gw, clock, _ = setup([rushed(), rushed(), rushed()])
    assert not offered(say(agent, 1, SES[0]))
    assert not offered(say(agent, 2, SES[0]))             # same chat: still one session
    r = say(agent, 3, SES[1])                              # second chat: the rule is met
    [card] = offered(r)
    assert card["title"] == "Make timed mocks easier?" and [o["option_id"] for o in card["options"]] == ["APPLY", "NO"]
    assert len(rows(agent)) == 3 and rows(agent, "offer")[0]["status"] == "proposed"
    assert not gw.called("recommendation.replan") and not [t for t, _ in gw.calls if t.startswith("assessment.")]


def test_only_explicit_reports_count(setup):
    agent, *_ = setup([rushed(explicit=False), rushed(explicit=False)])
    say(agent, 1, SES[0])
    r = say(agent, 2, SES[1])
    assert not offered(r) and [x["provenance"] for x in rows(agent)] == ["inferred", "inferred"]


def test_a_cue_with_no_activity_is_never_kept(setup):
    agent, *_ = setup([{**CALM, "feeling": "low"}, rushed(about="")])
    say(agent, 1, SES[0]); say(agent, 2, SES[1])
    assert rows(agent) == []


def test_the_same_turn_retried_counts_once(setup):
    agent, *_ = setup([rushed(), rushed()])
    say(agent, 1, SES[0]); say(agent, 1, SES[0])
    assert len(rows(agent)) == 1


def test_tracking_off_records_nothing_and_offers_nothing(setup):
    agent, *_ = setup([rushed(), rushed()], on=False)
    say(agent, 1, SES[0]); r = say(agent, 2, SES[1], "please keep it short")
    assert rows(agent) == [] and not offered(r) and r["text"] == "ok"   # the reply itself still works


def test_tracking_switched_off_deletes_what_was_kept_and_closes_the_offer(setup):
    agent, gw, clock, _ = setup([rushed(), rushed()])
    say(agent, 1, SES[0]); [card] = offered(say(agent, 2, SES[1]))
    agent.mood.switch.is_on = False                                      # the student used the panel
    r = agent.respond_card("S1", SES[1], card["card_id"], "APPLY")
    assert "off" in r["text"] and rows(agent) == [] and rows(agent, "offer") == []


def test_the_agent_tool_switches_tracking_and_wipes(setup, make_agent):
    backend = ScriptedBackend({"guard": [rushed(), CALM]})
    agent, gw, mb, sb, clock = make_agent([says("ok"), says("ok"), tools(call("mood_tracking", {"on": False})), says("Done.")],
                                           guard=ChatGuard(StructuredLLM(backend)))
    agent.mood.switch = Switch()
    say(agent, 1, SES[0])
    assert len(rows(agent)) == 1
    say(agent, 2, SES[0], "turn mood tracking off")
    assert agent.mood.switch.sets == [False] and rows(agent) == []


def test_a_decline_is_remembered(setup):
    agent, gw, clock, _ = setup([rushed()] * 6)
    say(agent, 1, SES[0]); [card] = offered(say(agent, 2, SES[1]))
    assert "won't bring that up" in agent.respond_card("S1", SES[1], card["card_id"], "NO")["text"]
    for i, ses in enumerate(SES * 2, 3):
        assert not offered(say(agent, i, ses))
    assert [o["status"] for o in rows(agent, "offer")] == ["declined"]


def test_an_accepted_offer_asks_the_agent_and_needs_fresh_reports_to_come_back(setup):
    agent, gw, clock, backend = setup([rushed()] * 4 + [CALM], replies=6)
    say(agent, 1, SES[0]); [card] = offered(say(agent, 2, SES[1]))
    r = agent.respond_card("S1", SES[1], card["card_id"], "APPLY")
    assert r["text"] == "ok" and rows(agent, "offer")[0]["status"] == "accepted"
    assert "timed mocks easier" in agent.store.session_messages("S1", SES[1], roles=("student",))[-1]["text"]
    assert not offered(say(agent, 3, SES[2]))      # old reports are used up; one new report is not enough


def test_one_open_offer_at_a_time_and_none_beside_another_card(setup):
    agent, gw, clock, _ = setup([rushed(), rushed(), rushed("hour-long videos", feeling="frustrated"),
                                 rushed("hour-long videos", feeling="frustrated")])
    say(agent, 1, SES[0]); assert len(offered(say(agent, 2, SES[1]))) == 1
    say(agent, 3, SES[0], "x")
    assert not offered(say(agent, 4, SES[1], "y"))   # the first offer is still open


def test_reports_expire_after_30_days(setup):
    agent, gw, clock, _ = setup([rushed(), rushed()])
    say(agent, 1, SES[0])
    clock.advance(days=31)
    assert not offered(say(agent, 2, SES[1])) and len(rows(agent)) == 1   # the old one was dropped on recording


def test_forget_removes_mood_rows(setup):
    agent, *_ = setup([rushed(), rushed()])
    say(agent, 1, SES[0]); say(agent, 2, SES[1])
    assert rows(agent) and rows(agent, "offer")
    agent.forget("S1")
    assert rows(agent) == [] and rows(agent, "offer") == []


def test_a_stopped_turn_records_nothing(setup):
    agent, *_ = setup([{**rushed(), "injection": True}])
    say(agent, 1, SES[0])
    assert rows(agent) == []


def test_the_guard_is_told_the_rules_and_the_known_activities(setup):
    agent, gw, clock, backend = setup([rushed(), CALM])
    say(agent, 1, SES[0]); say(agent, 2, SES[1])
    first, second = backend.calls[0][2], backend.calls[1][2]
    assert "mood_explicit" in backend.calls[0][1]
    assert "KNOWN_ACTIVITIES: []" in first
    assert "KNOWN_ACTIVITIES: ['timed mocks']" in second


def test_the_flag_turns_the_whole_feature_off(make_agent, monkeypatch):
    monkeypatch.setenv("MOOD_TRACKING", "0")
    agent, *_ = make_agent([says("ok")])
    assert agent.mood is None and agent.handle_turn("S1", SES[0], "hi")["text"] == "ok"
