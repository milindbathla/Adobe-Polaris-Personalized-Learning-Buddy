"""chat_agent_plan.md section 9.1: the rules code must hold whatever the model does."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chat_agent import trace
from chat_agent.gateway import inject, model_schema
from chat_agent.prompts import load_subagents
from chat_agent.server import create_app
from chat_agent.skills import SkillLibrary

from .conftest import SPECS, call, says, tools

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- server-owned arguments
def test_model_cannot_set_server_owned_arguments():
    spec = SPECS["calendar.create_event"]
    out = inject(spec, {"student_id": "S2", "student_requested": True, "caller": "STUDENT", "now": "x"}, "S1",
                 "2026-12-04T10:00:00+05:30")
    assert out == {"student_id": "S1", "student_requested": False, "caller": "CONVERSATION_AGENT"}
    assert "student_id" not in model_schema(SPECS["recommendation.set_pins"])["properties"]
    assert model_schema(SPECS["recommendation.set_pins"])["required"] == ["pins"]


def test_tools_called_with_injected_student(make_agent):
    agent, gw, *_ = make_agent([tools(call("load_skill", {"name": "plan"})),
                                tools(call("recommendation.get_record", {"student_id": "S2"})), says("ok")])
    agent.handle_turn("S1", "s_web_aaaaaa", "my record?")
    assert gw.called("recommendation.get_record")[-1]["student_id"] == "S1"


# ---------------------------------------------------------------- skills gate tools
def test_every_tool_is_offered_and_a_read_loads_its_skill_by_itself(make_agent):
    # no load_skill step: the read runs at once and its skill's rules join the instructions (latency, 2026-12-09)
    agent, gw, mb, *_ = make_agent([tools(call("recommendation.get_gaps", {})), says("ok")])
    agent.handle_turn("S1", "s_web_aaaaaa", "gaps?")
    tool_msg = [m for m in agent.store.session_messages("S1", "s_web_aaaaaa", roles=("tool",))
                if m["tool_name"] == "recommendation.get_gaps"][0]
    assert tool_msg["tool_ok"] is True
    assert "recommendation__get_gaps" in mb.calls[0]["tools"] and "load_skill" in mb.calls[0]["tools"]
    owner = [s.name for s in agent.skills.skills.values() if "recommendation.get_gaps" in s.tools][0]
    assert f"SKILL {owner}" in mb.calls[1]["messages"][0]["content"]          # its rules, from the next step
    assert owner in agent.store.loaded_skills("S1", "s_web_aaaaaa")            # and for the rest of the chat


def test_a_change_from_a_skill_not_loaded_waits_one_step_for_its_rules(make_agent):
    agent, gw, mb, *_ = make_agent([tools(call("recommendation.set_pins", {"pins": []})), says("ok")])
    agent.handle_turn("S1", "s_web_aaaaaa", "lock it")
    first = [m for m in agent.store.session_messages("S1", "s_web_aaaaaa", roles=("tool",))
             if m["tool_name"] == "recommendation.set_pins"][0]
    assert first["tool_ok"] is False and first["tool_result"]["error"] == "SKILL_RULES_LOADED"


def test_loaded_skill_stays_for_the_session(make_agent):
    agent, gw, mb, *_ = make_agent([tools(call("load_skill", {"name": "plan"})), says("a"), says("b")])
    agent.handle_turn("S1", "s_web_aaaaaa", "one")
    agent.handle_turn("S1", "s_web_aaaaaa", "two")
    assert "recommendation__get_plan" in mb.calls[-1]["tools"]


# ---------------------------------------------------------------- writes become cards
def pin_turn(agent, text="lock CHE331 in 2027-ODD"):
    return agent.handle_turn("S1", "s_web_aaaaaa", text)


PIN = [tools(call("load_skill", {"name": "plan-change"})),
       tools(call("recommendation.set_pins", {"pins": [{"code": "CHE331", "term": "2027-ODD"}]})),
       says("The card locks CHE331 into 2027-ODD.")]


def test_write_becomes_a_card_and_runs_only_on_yes(make_agent):
    agent, gw, *_ = make_agent(PIN)
    r = pin_turn(agent)
    assert gw.called("recommendation.set_pins") == []                      # nothing written yet
    assert gw.called("recommendation.check_plan_rules")                    # previewed
    (card,) = r["cards"]
    assert card["kind"] == "CONFIRM" and [o["option_id"] for o in card["options"]] == ["APPLY", "CANCEL"]
    assert "Lock CHE331 into 2027-ODD" in card["summary_lines"]

    r2 = agent.respond_card("S1", "s_web_aaaaaa", card["card_id"], "APPLY")
    (applied,) = gw.called("recommendation.set_pins")
    assert applied["student_id"] == "S1" and applied["pins"] == [{"code": "CHE331", "term": "2027-ODD"}]
    assert "Moved CHE331 to 2027-ODD." in r2["text"]                        # from the result, not the proposal
    assert r2["cards"][0]["kind"] == "UNDO"

    r3 = agent.respond_card("S1", "s_web_aaaaaa", card["card_id"], "APPLY")  # double tap
    assert len(gw.called("recommendation.set_pins")) == 1 and "already" in r3["text"]


def test_a_short_goal_is_a_card_confirmed_write(make_agent):
    """A short-term goal changes the plan's inputs, so it waits for the student's yes like any write."""
    goal = {"goal_id": "short_sk_vle_20261205", "skills": [{"skill_id": "sk_vle", "target_level": 3}],
            "target_date": "2027-01-15"}
    agent, gw, *_ = make_agent([tools(call("load_skill", {"name": "plan-change"})),
                                tools(call("recommendation.add_short_goal", goal)), says("The card adds it.")])
    r = agent.handle_turn("S1", "s_web_aaaaaa", "I need sk_vle by 15 January")
    assert gw.called("recommendation.add_short_goal") == []
    (card,) = r["cards"]
    assert card["title"] == "Add a short-term goal" and "By 2027-01-15" in card["summary_lines"]
    agent.respond_card("S1", "s_web_aaaaaa", card["card_id"], "APPLY")
    assert gw.called("recommendation.add_short_goal")[0]["skills"] == goal["skills"]


def test_undo_puts_the_old_value_back(make_agent):
    agent, gw, *_ = make_agent(PIN)
    card = pin_turn(agent)["cards"][0]
    undo = agent.respond_card("S1", "s_web_aaaaaa", card["card_id"], "APPLY")["cards"][0]
    r = agent.respond_card("S1", "s_web_aaaaaa", undo["card_id"], "UNDO")
    assert gw.called("recommendation.set_pins")[-1]["pins"] == []
    assert r["text"].startswith("Undone")
    assert agent.store.get_action("S1", card["card_id"])["status"] == "undone"


def test_decline_changes_nothing(make_agent):
    agent, gw, *_ = make_agent(PIN)
    card = pin_turn(agent)["cards"][0]
    r = agent.respond_card("S1", "s_web_aaaaaa", card["card_id"], "CANCEL")
    assert gw.called("recommendation.set_pins") == [] and "nothing changed" in r["text"].lower()


def test_second_open_write_on_same_target_is_busy(make_agent):
    agent, gw, *_ = make_agent([
        tools(call("load_skill", {"name": "plan-change"})),
        tools(call("recommendation.set_pins", {"pins": [{"code": "CHE331", "term": "2027-ODD"}]}, "a"),
              call("recommendation.set_pins", {"pins": [{"code": "CS330", "term": "2027-ODD"}]}, "b")),
        says("ok")])
    r = pin_turn(agent)
    assert len(r["cards"]) == 1
    errs = [m["tool_result"] for m in agent.store.session_messages("S1", "s_web_aaaaaa", roles=("tool",))
            if m["tool_name"] == "recommendation.set_pins" and not m["tool_ok"]]
    assert errs and errs[0]["error"] == "TARGET_BUSY"


def test_card_expires(make_agent):
    agent, gw, _, _, clock = make_agent(PIN)
    card = pin_turn(agent)["cards"][0]
    clock.advance(days=8)
    r = agent.respond_card("S1", "s_web_aaaaaa", card["card_id"], "APPLY")
    assert gw.called("recommendation.set_pins") == [] and "expired" in r["text"]


def test_policy_refuses_creating_a_class(make_agent):
    agent, gw, *_ = make_agent([
        tools(call("load_skill", {"name": "calendar-change"})),
        tools(call("calendar.user_edit", {"payload": {"action": "CREATE", "event_data": {
            "type": "COURSE", "title": "x", "start": "2026-12-05T10:00:00+05:30", "end": "2026-12-05T11:00:00+05:30"}}})),
        says("can't")])
    r = agent.handle_turn("S1", "s_web_aaaaaa", "add a class")
    assert r["cards"] == [] and gw.called("calendar.user_edit") == []


def test_calendar_change_replans_the_week_after_yes(make_agent):
    agent, gw, *_ = make_agent([
        tools(call("load_skill", {"name": "calendar-change"})),
        tools(call("calendar.user_edit", {"payload": {"action": "MOVE", "event_id": "evt_1", "patch": {
            "start": "2026-12-05T18:00:00+05:30", "end": "2026-12-05T18:30:00+05:30"}}})),
        says("card")])
    card = agent.handle_turn("S1", "s_web_aaaaaa", "move it to 6pm")["cards"][0]
    assert gw.called("calendar.propose_changes")[0]["changes"][0]["action"] == "UPDATE"
    agent.respond_card("S1", "s_web_aaaaaa", card["card_id"], "APPLY")
    assert gw.called("calendar.user_edit")[0]["payload"]["action"] == "MOVE"
    assert gw.called("recommendation.replan")[-1]["event"] == "calendar.changed"


def test_a_quiz_cannot_be_answered_in_the_chat(make_agent):
    """Quizzes are taken in the Quizzes tab (D166): a grading call from the chat never reaches the engine."""
    agent, gw, *_ = make_agent([
        tools(call("load_skill", {"name": "quiz"})),
        tools(call("assessment.submit_attempt", {"session_id": "s", "item_id": "i",
                                                 "submission": {"option_chosen": "B"}})),
        says("ok")])
    r = agent.handle_turn("S1", "s_web_aaaaaa", "B")
    assert r["cards"] == [] and gw.called("assessment.submit_attempt") == []


# ---------------------------------------------------------------- chat log and chat tools
def test_chat_tools_see_only_own_student(make_agent):
    agent, gw, *_ = make_agent([says("a"), says("b"), tools(call("load_skill", {"name": "chat-history"})),
                                tools(call("chat.search", {"query": "thermodynamics"})), says("c")])
    agent.handle_turn("S2", "s_web_bbbbbb", "I love thermodynamics")
    agent.handle_turn("S1", "s_web_aaaaaa", "hello")
    agent.handle_turn("S1", "s_web_aaaaaa", "what did I say about thermodynamics?")
    hits = [m["tool_result"] for m in agent.store.session_messages("S1", "s_web_aaaaaa", roles=("tool",))
            if m["tool_name"] == "chat.search"][0]["result"]
    assert all("thermodynamics" not in h["quote"] or h["session_id"] != "s_web_bbbbbb" for h in hits)
    assert agent.store.search("S2", "thermodynamics")  # the other student's own search finds it


def test_session_belongs_to_one_student(make_agent):
    agent, *_ = make_agent([says("a")])
    agent.handle_turn("S1", "s_web_aaaaaa", "hi")
    with pytest.raises(PermissionError):
        agent.handle_turn("S2", "s_web_aaaaaa", "hi")


def test_forget_erases_the_chat_log(make_agent):
    agent, *_ = make_agent(PIN)
    pin_turn(agent)
    out = agent.forget("S1")
    assert out["message"] > 0 and out["action"] == 1 and out["session"] == 1
    assert agent.turns("S1")["turns"] == []


def test_reloaded_turns_carry_their_cards_with_the_current_status(make_agent):
    agent, gw, _, _, clock = make_agent(PIN)
    live = pin_turn(agent)
    (card,) = live["cards"]

    def reloaded():
        return [t["cards"] for t in agent.turns("S1")["turns"] if t["role"] == "buddy"]

    assert reloaded() == [[{**card, "status": "proposed"}]]
    applied = agent.respond_card("S1", "s_web_aaaaaa", card["card_id"], "APPLY")
    agent.respond_card("S1", "s_web_aaaaaa", card["card_id"], "APPLY")        # double tap: no second Undo chip
    (undo,) = applied["cards"]
    calls = len(gw.calls)
    assert reloaded() == [[{**card, "status": "applied"}], [{**undo, "status": "proposed"}], []]
    assert all(t["cards"] == [] for t in agent.turns("S1")["turns"] if t["role"] == "student")
    # a page that starts after the first tap still gives the Undo chip to that tap's reply only
    last_two = agent.turns("S1", limit=2)["turns"]
    assert [t["cards"] for t in last_two] == [[], []]
    clock.advance(days=8)
    assert reloaded()[1] == [{**undo, "status": "expired"}]
    assert len(gw.calls) == calls                                             # reading the transcript runs nothing
    assert agent.store.get_action("S1", undo["card_id"])["status"] == "proposed"   # and writes nothing
    assert agent.turns("S2")["turns"] == []


# ---------------------------------------------------------------- placeholder model
def test_placeholder_model_says_so_and_shows_nothing_of_the_student(make_agent):
    agent, gw, *_ = make_agent(offline=True)
    r = agent.handle_turn("S1", "s_web_aaaaaa", "what's my plan?")
    assert r["text"].startswith("The chat model is not set up") and "GATE Chemical" not in r["text"]


# ---------------------------------------------------------------- subagents
def test_subagents_run_as_one_batch_and_ids_are_checked(make_agent):
    sub_out = ('{"summary": "CHE331 fits", "result": {"feasible": true}, "proposals": '
               '[{"tool": "recommendation.set_pins", "args": {"pins": []}, "why": "x"}], '
               '"ids_used": ["CHE331", "XX999"]}')
    agent, gw, mb, sb, _ = make_agent(
        [tools(call("spawn_agent", {"type": "course-move-checker", "task": "check CHE331",
                                    "inputs": {"courses": [{"code": "CHE331", "term": "2027-ODD"}]}})),
         says("It fits.")],
        sub=[says(sub_out)])
    agent.handle_turn("S1", "s_web_aaaaaa", "can I take CHE331 next year?")
    res = [m["tool_result"] for m in agent.store.session_messages("S1", "s_web_aaaaaa", roles=("tool",))
           if m["tool_name"] == "spawn_agent"][0]
    assert res["status"] == "ok" and res["ids_used"] == ["CHE331"] and res["unknown_ids_removed"] == ["XX999"]
    # the subagent saw only read tools of its skills
    assert "recommendation__set_pins" not in sb.calls[0]["tools"]
    assert "recommendation__check_plan_rules" in sb.calls[0]["tools"]


def test_background_result_is_shown_at_next_turn(make_agent):
    agent, gw, mb, sb, _ = make_agent(
        [tools(call("spawn_agent", {"type": "history-search", "task": "build", "background": True})),
         says("Preparing it."), says("Your quiz is ready.")],
        sub=[says('{"summary": "3 items ready", "result": {"item_ids": ["i1"]}, "proposals": [], "ids_used": []}')])
    agent.handle_turn("S1", "s_web_aaaaaa", "quiz me on dsa")
    agent.background.shutdown(wait=True)  # the spawned agent has finished; the next turn needs a pool again
    agent.background = trace.Pool(max_workers=4, thread_name_prefix="chat-subagent")
    agent.handle_turn("S1", "s_web_aaaaaa", "ready?")
    prompt = mb.calls[-1]["messages"][-1]["content"]
    assert "3 items ready" in prompt
    assert agent.store.undelivered_background("S1") == []


# ---------------------------------------------------------------- website contract
def test_website_contract_shapes(make_agent):
    agent, *_ = make_agent(PIN)
    c = TestClient(create_app(agent, api_key="k"))
    h = {"Authorization": "Bearer k"}
    assert c.post("/api/turn", json={}).status_code == 401
    r = c.post("/api/turn", headers=h, json={"student_id": "S1", "session_id": "s_web_aaaaaa", "text": "lock it",
                                             "pasted_blocks": [], "ui_context": {"screen": "CHAT"}}).json()
    assert set(r) == {"msg_id", "turn_id", "session_id", "text", "cards", "citations", "return_line", "created_at"}
    assert set(r["cards"][0]) == {"card_id", "title", "summary_lines", "options", "expires_at", "kind", "label",
                                  "tier", "source"}
    r2 = c.post(f"/api/cards/{r['cards'][0]['card_id']}/respond", headers=h,
                json={"student_id": "S1", "session_id": "s_web_aaaaaa", "option_id": "APPLY"}).json()
    assert r2["text"]
    t = c.get("/api/students/S1/turns?limit=60", headers=h).json()
    assert set(t) == {"turns", "more"} and {x["role"] for x in t["turns"]} <= {"student", "buddy"}
    assert set(t["turns"][0]) == {"turn_id", "session_id", "role", "text", "at", "cards"}
    assert c.post("/api/students/S1/forget-chats", headers=h, json={"confirm": "yes"}).status_code == 422
    assert c.post("/api/turn", headers=h, json={"student_id": "NOPE", "session_id": "s_web_aaaaaa",
                                                "text": "x"}).status_code == 404


# ---------------------------------------------------------------- skill files
def gateway_tool_names() -> set[str]:
    """Tool names registered by the real gateway, read from its source (no database needed)."""
    names: set[str] = set()
    for f in (ROOT / "agent_gateway").glob("*.py"):
        names |= set(re.findall(r'Tool\(\s*"([a-z_]+\.[a-z_]+)"', f.read_text(encoding="utf-8")))
        names |= set(re.findall(r'\badd\(\s*"([a-z_]+\.[a-z_]+)"', f.read_text(encoding="utf-8")))
    names |= set(re.findall(r'"name":\s*"(calendar\.[a-z_]+)"',
                            (ROOT / "calander object" / "src" / "api.py").read_text(encoding="utf-8")))
    return names


def test_every_skill_tool_exists():
    from chat_agent import catalog

    lib = SkillLibrary()
    assert set(lib.skills) == {"plan", "plan-change", "academic-rules", "quiz", "mastery", "calendar",
                               "calendar-change", "chat-history", "onboarding", "focus-timer", "knowledge", "materials", "workbook"}
    known = gateway_tool_names() | set(catalog.CHAT_TOOLS) | set(catalog.TIMER_TOOLS)
    for s in lib.skills.values():
        assert set(s.tools) <= known, (s.name, set(s.tools) - known)
        for section in ("## Purpose", "## Never"):
            assert section in s.body, (s.name, section)


def test_subagent_types_use_existing_skills():
    lib = SkillLibrary()
    agents = load_subagents()
    assert set(agents) == {"course-move-checker", "week-review", "goal-explainer", "history-search"}
    for a in agents.values():
        assert set(a.skills) <= set(lib.skills), a.name


# ---------------------------------------------------------------- first plan (D122)
def test_a_student_with_no_plan_is_not_planned_for_on_the_first_turn(make_agent):
    from .conftest import FakeGateway
    gw = FakeGateway()
    gw.handlers["recommendation.list_plans"] = lambda a: {"current_plan_version": None, "plans": []}
    agent, gw, *_ = make_agent([says("hi")], gw=gw)
    agent.handle_turn("S1", "s_web_aaaaaa", "hello")
    assert gw.called("recommendation.replan") == []


def test_create_preview_sends_an_event_the_calendar_accepts(make_agent):
    """propose_changes validates a whole event; the student's CREATE payload holds only what they said."""
    from agent_gateway.calendar_tools import load_calendar_package
    cal = load_calendar_package()
    agent, gw, *_ = make_agent()
    payload = {"action": "CREATE", "event_data": {"type": "STUDY_BLOCK", "title": "ESO201 study",
                                                  "start": "2026-12-05T18:00:00+05:30",
                                                  "end": "2026-12-05T19:00:00+05:30"}}
    agent.actions.preview("S1", "calendar.user_edit", {"student_id": "S1", "payload": payload})
    sent = gw.called("calendar.propose_changes")[0]["changes"][0]["event_data"]
    event = cal.CalendarEvent.model_validate(sent)
    assert (event.student_id, event.lock.value, event.source) == ("S1", "SOFT", "STUDENT")
    assert payload["event_data"].keys() == {"type", "title", "start", "end"}  # the card's own payload is untouched


def test_an_empty_model_reply_is_retried_then_refused(monkeypatch):
    """The model's hidden reasoning can use the whole token budget and leave no text: that is never an answer."""
    import sys
    from types import SimpleNamespace as NS
    from chat_agent.config import ModelConfig
    from chat_agent.llm import LiteLLMBackend

    def reply(text):
        return NS(choices=[NS(message=NS(content=text, tool_calls=None), finish_reason="stop")], usage=None)
    seen = []
    queue = [reply(""), reply("Here is your plan.")]
    monkeypatch.setitem(sys.modules, "litellm", NS(completion=lambda **kw: (seen.append(kw), queue.pop(0))[1]))
    b = LiteLLMBackend(ModelConfig("m/x", "k", "", 100))
    assert b.complete([{"role": "user", "content": "hi"}], []).text == "Here is your plan."
    assert seen[1]["max_tokens"] == 200 and seen[1]["reasoning_effort"] == "low"
    queue[:] = [reply(""), reply("")]
    with pytest.raises(RuntimeError):
        b.complete([{"role": "user", "content": "hi"}], [])
