"""Fixtures: a throwaway migrated Postgres per test (TEST_DATABASE_URL or pgserver, as the rest of the suite), a
fake gateway that records calls, and scripted models. No test calls a real model or a running gateway."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable

import psycopg
import pytest

from chat_agent.agent import ChatAgent
from chat_agent.clock import IST
from chat_agent.config import ModelConfig, Settings
from chat_agent.llm import Completion, OfflineBackend, ScriptedBackend, ToolCall
from chat_agent.store import ChatStore

S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}
O = {"type": "object"}
A = {"type": "array"}


def obj(props: dict[str, Any], req: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": req or [], "additionalProperties": False}


SID = {"student_id": S}
# a subset of the real gateway's tools with their real argument names and write flags
SPECS: dict[str, dict[str, Any]] = {
    "recommendation.get_record": {"parameters": obj(SID, ["student_id"]), "mutates": False},
    "recommendation.get_plan": {"parameters": obj({**SID, "version": I, "part": S}, ["student_id"]), "mutates": False},
    "recommendation.list_plans": {"parameters": obj(SID, ["student_id"]), "mutates": False},
    "recommendation.get_gaps": {"parameters": obj(SID, ["student_id"]), "mutates": False},
    "recommendation.explain_item": {"parameters": obj({**SID, "rec_id": S, "version": I}, ["student_id", "rec_id"]),
                                    "mutates": False},
    "recommendation.catalogue": {"parameters": obj({"what": S}, ["what"]), "mutates": False},
    "recommendation.check_plan_rules": {"parameters": obj({**SID, "version": I, "edits": A, "rule_ids": A,
                                                           "include_passed": B}, ["student_id"]), "mutates": False},
    "recommendation.get_rulebook": {"parameters": obj({"rule_id": S, "status": S}), "mutates": False},
    "recommendation.set_pins": {"parameters": obj({**SID, "pins": A, "now": S, "replan": B}, ["student_id", "pins"]),
                                "mutates": True},
    "recommendation.switch_goal": {"parameters": obj({**SID, "new_profile_ref": S, "new_goal_id": S, "target_date": S,
                                                      "now": S}, ["student_id", "new_profile_ref", "new_goal_id"]),
                                   "mutates": True},
    "recommendation.update_preferences": {"parameters": obj({**SID, "patch": O, "reject_items": A, "unreject_items": A,
                                                             "completed_items": A, "now": S, "replan": B},
                                                            ["student_id"]), "mutates": True},
    "recommendation.update_record": {"parameters": obj({**SID, "completed": A, "backlogs": A, "clear_backlogs": A,
                                                        "current_courses": A, "cpi": {"type": "number"},
                                                        "close_term": B, "now": S, "replan": B, "dry_run": B},
                                                       ["student_id"]), "mutates": True},
    "recommendation.add_short_goal": {"parameters": obj({**SID, "goal_id": S, "skills": A, "target_date": S, "now": S,
                                                         "replan": B}, ["student_id", "goal_id", "skills",
                                                                        "target_date"]), "mutates": True},
    "recommendation.revert_plan": {"parameters": obj({**SID, "to_version": I, "now": S}, ["student_id", "to_version"]),
                                   "mutates": True},
    "recommendation.replan": {"parameters": obj({**SID, "event": S, "now": S, "dry_run": B, "include_plan": B},
                                                ["student_id", "event"]), "mutates": True},
    "recommendation.set_rule_settings": {"parameters": obj({**SID, "rules": O, "now": S, "replan": B},
                                                           ["student_id", "rules"]), "mutates": True},
    "recommendation.record_rule_waiver": {"parameters": obj({**SID, "waiver": O, "now": S, "replan": B},
                                                            ["student_id", "waiver"]), "mutates": True},
    "calendar.query": {"parameters": {"type": "object", "required": ["student_id"],
                                      "properties": {**SID, "from": S, "to": S, "types": A, "status": S}},
                       "mutates": False},
    "calendar.deadline_horizon": {"parameters": obj({**SID, "from": S, "horizon_days": I}, ["student_id", "from"]),
                                  "mutates": False},
    "calendar.free_slots": {"parameters": {"type": "object", "required": ["student_id", "from", "to"],
                                           "properties": {**SID, "from": S, "to": S, "min_minutes": I}},
                            "mutates": False},
    "calendar.propose_changes": {"parameters": {"type": "object", "required": ["student_id", "changes"],
                                                "properties": {**SID, "changes": A, "dry_run": B}}, "mutates": False},
    "calendar.user_edit": {"parameters": obj({**SID, "payload": O}, ["student_id", "payload"]), "mutates": True},
    "calendar.add_exam": {"parameters": obj({**SID, "exam_id": S}, ["student_id", "exam_id"]), "mutates": True},
    "calendar.exam_options": {"parameters": obj({**SID, "all": B, "now": S}, ["student_id"]), "mutates": False},
    "calendar.create_event": {"parameters": {"type": "object", "required": ["student_id"],
                                             "properties": {**SID, "student_requested": B, "caller": S}},
                              "mutates": True},
    "assessment.get_signals": {"parameters": obj({**SID, "now": S}, ["student_id"]), "mutates": False},
    "assessment.list_items": {"parameters": obj({**SID, "skill": S, "status": S, "limit": I}), "mutates": False},
    "assessment.list_skills": {"parameters": obj({"query": S, "kind": S, "goal": S, "course_code": S, "limit": I}),
                               "mutates": False},
    "assessment.get_item": {"parameters": obj({"item_id": S, "include_key": B}, ["item_id"]), "mutates": False},
    "assessment.start_session": {"parameters": obj({**SID, "assessment_type": S, "item_ids": A, "serve": S},
                                                   ["student_id", "assessment_type", "item_ids"]), "mutates": True},
    "assessment.submit_attempt": {"parameters": obj({**SID, "session_id": S, "item_id": S, "submission": O},
                                                    ["student_id", "session_id", "item_id", "submission"]),
                                  "mutates": True},
}
for _n, _s in SPECS.items():
    _s.setdefault("name", _n)
    _s.setdefault("description", f"{_n} (test)")
    _s.setdefault("slow", False)


CATALOGUE = {"goals": [{"id": "g_gate_che", "name": "GATE Chemical"}, {"id": "g_ds", "name": "Data science"}],
             "courses": [{"code": "CHE331"}, {"code": "CS330"}], "skills": [{"id": "sk_dsa"}]}


class FakeGateway:
    """Records every call; answers from ``handlers`` (tool -> fn(args) -> result) or with a default."""

    def __init__(self):
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            "recommendation.get_record": lambda a: {"programme_id": "BTECH_CHE", "current_year": 3,
                                                    "current_term": "2026-ODD", "cpi": 7.8, "completed": [],
                                                    "completed_credits": 120, "current": []},
            "recommendation.get_plan": lambda a: {"current_plan_version": 1,
                                                  "plan": {"plan_version": 1, "active_goal_refs": ["g_gate_che"]}},
            "recommendation.list_plans": lambda a: {"current_plan_version": 1,
                                                    "plans": [{"plan_version": 1, "trigger": "INITIAL"}]},
            "recommendation.get_gaps": lambda a: {"gaps": [{"skill_id": "sk_fluid_mech", "current": 0.0,
                                                            "target": 3.0}]},
            "recommendation.catalogue": lambda a: {a["what"]: CATALOGUE.get(a["what"], [])},
            "recommendation.check_plan_rules": lambda a: {"feasible": True, "results": []},
            "recommendation.set_pins": lambda a: {"pins": a["pins"], "unplaced_pins": [],
                                                  "replan": {"diff": {"explanations": ["Moved CHE331 to 2027-ODD."]},
                                                             "validation_ok": True}},
            "calendar.query": lambda a: {"events": [{"event_id": "evt_1", "title": "Revision", "type": "STUDY_BLOCK",
                                                     "start": "2026-12-05T10:00:00+05:30",
                                                     "end": "2026-12-05T10:30:00+05:30", "status": "SCHEDULED",
                                                     "lock": "FLEXIBLE", "version": 1}]},
            "calendar.deadline_horizon": lambda a: {"deadlines": []},
            "calendar.propose_changes": lambda a: {"diff": {"updated": 1}, "conflicts": [], "needs_confirmation": True},
            "calendar.user_edit": lambda a: {"ok": True, "data": {"action": a["payload"]["action"],
                                                                  "event_id": a["payload"].get("event_id", "evt_new"),
                                                                  "event": {"title": "Revision"}}},
            "recommendation.replan": lambda a: {"diff": {"explanations": []}, "validation_ok": True},
        }

    def tool_specs(self) -> dict[str, dict[str, Any]]:
        return SPECS

    def execute(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool, args))
        h = self.handlers.get(tool)
        if h is None:
            return {"ok": True, "tool": tool, "result": {}}
        try:
            return {"ok": True, "tool": tool, "result": h(args)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "tool": tool, "error": getattr(e, "code", "INVALID_REQUEST"), "message": str(e)}

    def called(self, tool: str) -> list[dict[str, Any]]:
        return [a for t, a in self.calls if t == tool]


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 4, 10, 0, tzinfo=IST)

    def __call__(self) -> datetime:
        return self.t

    def advance(self, **kw: Any) -> None:
        self.t += timedelta(**kw)


@pytest.fixture(scope="session")
def dbs(tmp_path_factory):
    try:
        from backend.app.db.devdb import TestDatabases
        d = TestDatabases(tmp_path_factory.mktemp("chatdb"))
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no test Postgres (set TEST_DATABASE_URL): {type(e).__name__}: {e}")
    yield d
    d.close()


@pytest.fixture
def db_url(dbs):
    url = dbs.new()
    with psycopg.connect(url, autocommit=True) as c:
        for sid in ("S1", "S2"):
            c.execute("INSERT INTO student.student (student_id, programme_id, current_year, current_term) "
                      "VALUES (%s, 'BTECH_CHE', 3, '2026-ODD')", (sid,))
    yield url
    dbs.drop(url)


def settings(**kw: Any) -> Settings:
    base = dict(main=ModelConfig("test/main", "", ""), sub=ModelConfig("test/sub", "", ""), gateway_url="",
                gateway_key="", orch_url="", orch_key="", database_url="", api_key="", max_steps=8, max_subagent_steps=6,
                subagent_timeout_s=20, max_parallel_subagents=3, card_ttl_days=7, tool_result_chars=12000,
                recent_turns=10, timeout_s=10, review_mode="tools")  # the service default is reads
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def make_agent(db_url):
    def make(main: list[Completion] | None = None, sub: list[Completion] | None = None, offline: bool = False,
             gw: FakeGateway | None = None, clock: Clock | None = None, guard: Any = None, memory: Any = None, cfg: dict | None = None):
        gw = gw or FakeGateway()
        clock = clock or Clock()
        mb = OfflineBackend() if offline else ScriptedBackend(main or [])
        sb = ScriptedBackend(sub or [])
        agent = ChatAgent(settings(**(cfg or {})), ChatStore(db_url), gw, mb, sb, clock=clock, guard=guard, memory=memory)
        return agent, gw, mb, sb, clock
    return make


def call(name: str, args: dict[str, Any], cid: str = "c1") -> ToolCall:
    return ToolCall(id=cid, name=name.replace(".", "__"), arguments=args)


def says(text: str) -> Completion:
    return Completion(text=text)


def tools(*calls: ToolCall) -> Completion:
    return Completion(tool_calls=list(calls))
