"""Tests for the focus-timer skill and live timer tools."""
from __future__ import annotations

from .conftest import SPECS, FakeGateway, S, call, obj, says, tools


def _timer_gateway(running=None):
    gw = FakeGateway()
    gw.specs = {
        **SPECS,
        "workbook.start_study": {
            "name": "workbook.start_study",
            "description": "start study",
            "parameters": obj({"student_id": S, "course_code": S, "skill_id": S, "topic": S, "session_id": S,
                               "actor": S, "now": S}, ["student_id"]),
            "mutates": True,
            "slow": False,
        },
        "workbook.stop_study": {
            "name": "workbook.stop_study",
            "description": "stop study",
            "parameters": obj({"student_id": S, "session_id": S, "note": S, "actor": S, "now": S}, ["student_id"]),
            "mutates": True,
            "slow": False,
        },
        "workbook.list_study": {
            "name": "workbook.list_study",
            "description": "list study",
            "parameters": obj({"student_id": S, "limit": {"type": "integer"}}, ["student_id"]),
            "mutates": False,
            "slow": False,
        },
        "workbook.study_summary": {
            "name": "workbook.study_summary",
            "description": "study summary",
            "parameters": obj({"student_id": S, "period": S, "now": S}, ["student_id"]),
            "mutates": False,
            "slow": False,
        },
    }
    gw.tool_specs = lambda: gw.specs  # type: ignore[method-assign]
    state = {"running": running}

    def start(a):
        state["running"] = {"session_id": "study_1", "started_at": a["now"]}
        return {"session_id": "study_1", "started_at": a["now"]}

    def stop(a):
        if not state["running"]:
            raise RuntimeError("no study timer is running")
        state["running"] = None
        return {"session_id": "study_1", "minutes": 1.0}

    gw.handlers["workbook.start_study"] = start
    gw.handlers["workbook.stop_study"] = stop
    gw.handlers["workbook.list_study"] = lambda a: {"sessions": [], "running": state["running"]}
    gw.handlers["workbook.study_summary"] = lambda a: {"period": "week", "minutes": 45, "streak_days": 2}
    return gw


def test_timer_tool_loads_the_focus_timer_skill_by_itself(make_agent):
    gw = _timer_gateway()
    agent, *_ = make_agent([tools(call("timer.start", {"mode": "countdown", "minutes": 1})), says("ok")], gw=gw)
    agent.handle_turn("S1", "s_web_aaaaaa", "start a 1 minute focus timer")
    assert "focus-timer" in agent.store.loaded_skills("S1", "s_web_aaaaaa")


def test_start_one_minute_focus_timer(make_agent):
    gw = _timer_gateway()
    agent, gw, *_ = make_agent([
        tools(call("load_skill", {"name": "focus-timer"})),
        tools(call("timer.start", {"mode": "countdown", "minutes": 1})),
        says("Started a 1-minute countdown focus timer."),
    ], gw=gw)
    r = agent.handle_turn("S1", "s_web_aaaaaa", "start a 1 minute focus timer")
    assert r["cards"] == []
    assert gw.called("workbook.start_study")[-1]["student_id"] == "S1"
    assert r["client_actions"] == [{
        "type": "focus_timer",
        "action": "start",
        "mode": "countdown",
        "minutes": 1,
        "session_synced": True,
        "started_at": "2026-12-04T10:00:00+05:30",
    }]


def test_pause_resume_stop_and_status(make_agent):
    gw = _timer_gateway(running={"session_id": "study_0", "started_at": "2026-12-04T09:50:00+05:30"})
    agent, gw, *_ = make_agent([
        tools(call("load_skill", {"name": "focus-timer"})),
        tools(call("timer.status", {})),
        tools(call("timer.pause", {})),
        says("Paused."),
        tools(call("timer.resume", {})),
        says("Resumed."),
        tools(call("timer.stop", {"note": "done"})),
        says("Stopped."),
    ], gw=gw)

    running_ui = {"focus_timer": {"mode": "countdown", "status": "running", "phase": "focus",
                                  "round": 1, "remaining_seconds": 45, "countdown": 1}}
    r1 = agent.handle_turn("S1", "s_web_aaaaaa", "pause my timer", ui_context=running_ui)
    assert r1["client_actions"] == [{"type": "focus_timer", "action": "pause", "session_synced": True, "saved_minutes": 1.0}]
    status_msg = [m for m in agent.store.session_messages("S1", "s_web_aaaaaa", roles=("tool",))
                  if m["tool_name"] == "timer.status"][0]
    assert status_msg["tool_result"]["timer"]["remaining_seconds"] == 45

    paused_ui = {"focus_timer": {"mode": "countdown", "status": "paused", "phase": "focus",
                                 "round": 1, "remaining_seconds": 45, "countdown": 1}}
    r2 = agent.handle_turn("S1", "s_web_aaaaaa", "resume my timer", ui_context=paused_ui)
    assert r2["client_actions"] == [{"type": "focus_timer", "action": "resume", "session_synced": True,
                                     "started_at": "2026-12-04T10:00:00+05:30"}]

    r3 = agent.handle_turn("S1", "s_web_aaaaaa", "stop my timer", ui_context=running_ui)
    assert r3["client_actions"] == [{"type": "focus_timer", "action": "stop", "session_synced": True, "saved_minutes": 1.0}]
    assert gw.called("workbook.stop_study")[-1]["note"] == "done"


def test_configure_pomodoro_and_countdown(make_agent):
    gw = _timer_gateway()
    agent, *_ = make_agent([
        tools(call("load_skill", {"name": "focus-timer"})),
        tools(call("timer.configure", {"short_break_minutes": 10, "sound": True})),
        says("Updated pomodoro break."),
        tools(call("timer.start", {"mode": "pomodoro", "minutes": 50, "short_break_minutes": 10})),
        says("Started 50/10 pomodoro."),
    ], gw=gw)
    r1 = agent.handle_turn("S1", "s_web_aaaaaa", "set short break to 10 min and turn on sound")
    assert r1["client_actions"] == [{"type": "focus_timer", "action": "configure", "mode": "pomodoro",
                                     "short_break_minutes": 10, "sound": True}]
    r2 = agent.handle_turn("S1", "s_web_aaaaaa", "start a 50/10 pomodoro")
    assert r2["client_actions"][0]["mode"] == "pomodoro"
    assert r2["client_actions"][0]["minutes"] == 50
    assert r2["client_actions"][0]["short_break_minutes"] == 10

