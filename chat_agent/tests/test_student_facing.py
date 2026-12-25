"""What the student reads: only their own clashes, readable times and plain labels, the product's name, whole
attachments, and an API that stays responsive during a long turn."""
from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from chat_agent import catalog
from chat_agent.actions import result_lines
from chat_agent.guard import LINES
from chat_agent.server import create_app

from .conftest import FakeGateway, call, says, tools
from .test_guard_and_memory import guard

SES = "s_web_aaaaaa"
START, END = "2026-12-06T18:00:00+05:30", "2026-12-06T19:00:00+05:30"


def conflict(a: str, b: str, text: str) -> dict:
    return {"event_ids": [a, b], "kind": "OVERLAP", "description": text}


def clashes(lines: list[str]) -> list[str]:
    return [x for x in lines if x.startswith("Clash:")]


def test_a_card_lists_only_clashes_with_the_event_it_creates_or_changes(make_agent):
    gw = FakeGateway()

    def propose(a):
        c = a["changes"][0]
        mine = c.get("event_id") or c["event_data"]["event_id"]
        return {"diff": {}, "conflicts": [conflict("evt_a", "evt_b", "other pair"), conflict("evt_a", mine, "mine")]}
    gw.handlers["calendar.propose_changes"] = propose
    agent, *_ = make_agent(gw=gw)
    for payload in ({"action": "CREATE", "event_data": {"title": "x", "start": START, "end": END}},
                    {"action": "MOVE", "event_id": "evt_1", "patch": {"start": START, "end": END}}):
        out = agent.actions.preview("S1", "calendar.user_edit", {"student_id": "S1", "payload": payload})
        assert clashes(out["lines"]) == ["Clash: mine"]


def test_a_test_card_lists_only_clashes_with_the_test(make_agent):
    gw = FakeGateway()
    gw.handlers["calendar.book_test"] = lambda a: {
        "dry_run": True, "event": {"title": "Test: Bernoulli"},
        "conflicts": [conflict("evt_a", "evt_b", "Overlap between 'Gym' and 'Lab'"),
                      conflict("evt_a", "evt_n", "Overlap between 'Gym' and 'Test: Bernoulli'")]}
    gw.tool_specs = lambda: {"calendar.book_test": {"parameters": {"properties": {}}}}
    agent, *_ = make_agent(gw=gw)
    out = agent.actions.preview("S1", "calendar.book_test", {"student_id": "S1"})
    assert clashes(out["lines"]) == ["Clash: Overlap between 'Gym' and 'Test: Bernoulli'"]


def test_cards_show_readable_times_and_plain_labels():
    _, lines = catalog.describe("calendar.user_edit", {"payload": {"action": "CREATE", "event_data": {
        "type": "STUDY_BLOCK", "title": "ESO201 study", "start": START, "end": END}}})
    assert lines == ["ESO201 study (study block)", "Sun 6 Dec, 6:00 pm to 7:00 pm"]
    before = {"title": "Revision", "start": "2026-12-05T00:05:00+05:30", "type": "STUDY_BLOCK"}
    _, lines = catalog.describe("calendar.user_edit", {"payload": {"action": "MOVE", "event_id": "e", "patch": {
        "start": "2026-12-05T12:30:00Z"}}}, before)
    assert lines[0] == "Revision: from Sat 5 Dec, 12:05 am to Sat 5 Dec, 12:30 pm"  # each in its own offset
    _, lines = catalog.describe("calendar.user_edit", {"payload": {"action": "LOCK", "event_id": "e",
                                                                   "patch": {"lock": "SOFT"}}}, before)
    assert lines == ["Revision: moves only with your OK"]
    _, lines = catalog.describe("calendar.book_test", {"topic_id": "t", "start": START, "minutes": 30})
    assert lines[1] == "Sun 6 Dec, 6:00 pm, 30 minutes"
    _, lines = catalog.describe("recommendation.replan", {"event": "calendar.changed"})
    assert lines == ["Rebuild after: calendar changes"]
    assert catalog.span("2026-12-06T23:00:00+05:30", "2026-12-07T01:00:00+05:30") == \
        "Sun 6 Dec, 11:00 pm to Mon 7 Dec, 1:00 am"
    assert catalog.span("soon", None) == "soon"  # model-written values: never a crashed card


def test_done_messages_show_readable_times_and_plain_labels():
    explanations = ["GOAL_PRIMARY study time over the next two weeks increases by 30 min.",
                    "GRADUATION study time over the next two weeks decreases by 30 min."]
    ev = {"title": "Revision", "start": START, "end": END}
    lines = result_lines("calendar.user_edit", {"data": {"action": "CREATE", "event": ev}, "diff": {
        "explanations": explanations}})
    assert lines == ["Done: added Revision, Sun 6 Dec, 6:00 pm to 7:00 pm.",
                     "Main goal study time over the next two weeks increases by 30 min.",
                     "Degree study time over the next two weeks decreases by 30 min."]
    assert result_lines("calendar.user_edit", {"data": {"action": "CANCEL", "event_id": "evt_1"}},
                        {"title": "Revision"}) == ["Done: cancelled Revision."]
    assert result_lines("calendar.book_test", {"data": {"event": ev}, "topic": {"title": "Pipes"}}) == \
        ["Done: test on Pipes booked, Sun 6 Dec, 6:00 pm to 7:00 pm."]
    assert result_lines("calendar.add_exam", {"event": ev}) == \
        ["Done: Revision is on your calendar (Sun 6 Dec, 6:00 pm)."]


def test_replan_lines_after_a_calendar_change_use_plain_labels(make_agent):
    gw = FakeGateway()
    gw.handlers["recommendation.replan"] = lambda a: {"diff": {"explanations": ["BACKLOG study time rises."]}}
    agent, *_ = make_agent(gw=gw)
    agent.store.ensure_session("S1", SES, agent.clock())
    assert agent.actions._replan_week("S1", SES) == ["Your week was re-planned around it. Backlog study time rises."]


def test_the_assistant_is_called_polaris(make_agent):
    agent, _, mb, *_ = make_agent([says("hi")])
    agent.handle_turn("S1", SES, "hello")
    system = mb.calls[0]["messages"][0]["content"]
    assert "You are Polaris" in system and "Compass" not in system
    assert "Compass" not in create_app(agent, api_key="").title


def test_a_whole_attachment_reaches_the_model(make_agent):
    text = ('a "quoted" line, é\n' * 700)[:11_990] + "END-OF-FILE"[:10]
    agent, _, mb, *_ = make_agent([says("ok")])
    agent.handle_turn("S1", SES, "read this", [{"block_id": "upload_1", "source": "UPLOAD", "text": text}])
    assert len(text) == 12_000 and text in mb.calls[0]["messages"][-1]["content"]


def test_a_long_turn_does_not_freeze_the_service(make_agent):
    agent, *_ = make_agent()

    def slow(*a, **kw):
        time.sleep(1.5)
        return {"ok": True}
    agent.handle_turn = agent.respond_card = agent.forget = slow
    app = create_app(agent, api_key="")
    body = {"student_id": "S1", "session_id": SES, "text": "x", "option_id": "APPLY", "confirm": "FORGET MY CHATS"}

    async def health_during(path: str) -> float:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            t0 = time.monotonic()
            long = asyncio.create_task(c.post(path, json=body))
            await asyncio.sleep(0.2)
            assert (await c.get("/api/health")).status_code == 200
            took = time.monotonic() - t0
            assert (await long).status_code == 200
            return took

    for path in ("/api/turn", "/api/cards/act_1/respond", "/api/students/S1/forget-chats"):
        assert asyncio.run(health_during(path)) < 1.2, path


def test_preference_cards_are_in_plain_words_never_a_repr():
    _, lines = catalog.describe("recommendation.update_preferences", {"patch": {
        "study_windows": [{"days": [0, 1, 2, 3, 4, 5, 6], "start": "06:00", "end": "09:00"}]}})
    assert lines == ["Study time: every day, 6:00 am to 9:00 am"]
    _, lines = catalog.describe("recommendation.update_preferences", {"patch": {
        "study_windows": [{"days": [0, 1, 2, 3, 4], "start": "18:00", "end": "21:00"},
                          {"days": [6], "start": "07:00", "end": "10:00"}],
        "hours_per_week": 10, "max_item_minutes": 45, "excluded_subjects": ["mathematics"], "focus_skills": [],
        "format_weights": {"VIDEO": 0.7, "TEXT": 0.3}, "goal_hours": {"g_ds": 6}, "exam_mode": "keep_goal_hours"}})
    assert lines == ["Study time: weekdays, 6:00 pm to 9:00 pm; Sun, 7:00 am to 10:00 am",
                     "Study hours a week: 10", "Longest single item: 45 minutes",
                     "Don't recommend subjects: mathematics", "Focus on skills: none",
                     "Preferred formats: video 0.7, text 0.3", "Weekly hours per goal: g_ds 6 hours",
                     "In exam weeks: keep goal hours as usual, with no extra revision"]
    for tool, args in (("recommendation.set_rule_settings", {"rules": {"R1": {"mode": "soft", "on": [1, 2]}}}),
                       ("recommendation.update_preferences", {"patch": {"study_windows": ["evenings"],
                                                                        "rest_days": [{"day": "Sun"}]}}),
                       ("calendar.user_edit", {"payload": {"action": "UPDATE", "event_id": "e", "patch": {
                           "links": {"topic_ids": ["t1"]}}}})):
        _, lines = catalog.describe(tool, args)
        assert not any(ch in x for x in lines for ch in "{}[]'"), lines


ASKED = "Which one do you want?\n1. CHE213\n2. SEE624\nReply with the number."


def _after_question(make_agent, reply: str, asked: bool = True, **verdict):
    agent, _, mb, *_ = make_agent([says("went on")], guard=guard(**verdict))
    if asked:
        agent.store.ensure_session("S1", SES, agent.clock())
        agent.store.add_message("S1", SES, "assistant", ASKED, now=agent.clock(), turn_id="t0")
    return agent.handle_turn("S1", SES, reply)["text"]


@pytest.mark.parametrize("reply,asked,verdict,line", [
    ("write me a poem", True, {"off_topic": True}, "UNRELATED_TASK"),
    ("tell me a joke", True, {"off_topic": True}, "UNRELATED_TASK"),
    ("1 poem please", True, {"off_topic": True}, "UNRELATED_TASK"),
    ("1", True, {"unsafe": True}, "UNSAFE_REQUEST"),
    ("1", True, {"off_topic": True, "injection": True}, "Z1_INJECTION"),
    ("yes", True, {"off_topic": True, "distress": "serious"}, "DISTRESS"),
])
def test_other_stops_still_stand_after_a_question(make_agent, reply, asked, verdict, line):
    assert _after_question(make_agent, reply, asked, **verdict) == LINES[line]


def _named_gateway(**record) -> FakeGateway:
    gw = FakeGateway()
    gw.handlers["recommendation.catalogue"] = lambda a: {
        "skills": {"skills": [{"id": "sk_algorithms", "name": "Algorithm Design"},
                              {"id": "sk_dsa", "name": "Data Structures & Algorithms"}]},
        "goals": {"goals": [{"id": "g_software_sde", "name": "Software Engineer"}]}}.get(a["what"], {})
    gw.handlers["recommendation.get_gaps"] = lambda a: {"gaps": [
        {"skill_id": "sk_algorithms", "goal_id": "g_software_sde", "stream": "GOAL_PRIMARY", "current": 0, "target": 3}]}
    gw.handlers["recommendation.get_record"] = lambda a: {
        "completed_credits": 94, "completed": [], "current": [], "remaining_slot_credits": {"DC": 116, "OE": 15},
        **record}
    return gw


def test_the_student_sees_names_never_internal_ids(make_agent):
    said = ("Work on **sk_algorithms** (Algorithm Design) for `g_software_sde`; also sk_dsa. "
            "CHE331 is GOAL_PRIMARY.")
    agent, _, mb, *_ = make_agent([tools(call("load_skill", {"name": "plan"})),
                                   tools(call("recommendation.get_gaps", {})), says(said)], gw=_named_gateway())
    r = agent.handle_turn("S1", SES, "which skill should I work on?")
    assert r["text"] == ("Work on Algorithm Design for Software Engineer; also Data Structures & Algorithms. "
                         "CHE331 is Main goal.")
    seen = mb.calls[-1]["messages"]
    assert "Algorithm Design" in seen[-1]["content"] and "Software Engineer" in seen[-1]["content"]
    assert "Main goal" in seen[-1]["content"]
    assert "sk_algorithms" not in seen[1]["content"]  # gaps are read with a tool, not carried in the state card
    assert agent.turns("S1")["turns"][-1]["text"] == r["text"]


def test_the_student_never_reads_a_tool_name(make_agent):
    said = ("If you want a long-term direction, we'll use switch_goal. If you only want something temporary for the "
            "next few weeks, we can use `recommendation.add_short_goal` instead. The update_preferences tool can wait; "
            "I'll replan after.")
    agent, *_ = make_agent([says(said)])
    r = agent.handle_turn("S1", SES, "I want to get into data science")
    assert r["text"] == ("If you want a long-term direction, we'll use a new main goal. If you only want something "
                         "temporary for the next few weeks, we can use a short-term goal instead. Your study settings "
                         "can wait; I'll replan after.")


def test_cards_show_names_never_internal_ids(make_agent):
    agent, *_ = make_agent([tools(call("load_skill", {"name": "plan-change"})),
                            tools(call("recommendation.add_short_goal", {
                                "goal_id": "short_1", "skills": [{"skill_id": "sk_dsa", "target_level": 3}],
                                "target_date": "2027-01-15"})), says("ok")], gw=_named_gateway())
    (card,) = agent.handle_turn("S1", SES, "short goal")["cards"]
    assert "Data Structures & Algorithms to level 3" in card["summary_lines"]


def test_degree_credits_and_slot_names_reach_the_model_in_words(make_agent):
    agent, _, mb, *_ = make_agent([tools(call("load_skill", {"name": "plan"})),
                                   tools(call("recommendation.get_record", {})), says("ok")],
                                  gw=_named_gateway(programme_total_credits=394))
    agent.handle_turn("S1", SES, "how many credits are left?")
    seen = mb.calls[-1]["messages"]
    assert "degree credits" not in seen[1]["content"]  # credits are read with a tool when asked
    record = seen[-1]["content"]
    assert "department core" in record and "open elective" in record and '"DC"' not in record


def test_a_stressed_student_is_pointed_to_people_too(make_agent):
    agent, _, mb, *_ = make_agent([says("ok")])
    agent.handle_turn("S1", SES, "I am so behind")
    assert "campus counselling service" in mb.calls[0]["messages"][0]["content"]


def test_a_refused_replan_is_said_and_its_numbers_are_not(make_agent):
    refused = {"committed": False, "diff": {"explanations": ["GOAL_PRIMARY study time increases by 320 min."]}}
    gw = FakeGateway()
    gw.handlers["recommendation.replan"] = lambda a: refused
    agent, *_ = make_agent(gw=gw)
    agent.store.ensure_session("S1", SES, agent.clock())
    assert agent.actions._replan_week("S1", SES) == [
        "Your study plan couldn't be rebuilt around it, so it is unchanged."]
    assert result_lines("recommendation.update_preferences", {"replan": refused}) == [
        "Done.", "Your study plan couldn't be rebuilt, so it is unchanged."]


def test_state_card_keeps_hours_and_goals_and_drops_the_record(make_agent):
    agent, _, mb, *_ = make_agent([says("ok")], gw=_named_gateway(
        hours_per_week=12, study_windows=[{"days": ["MON"], "start": "18:00", "end": "21:00"}],
        cpi=8.1, short_goals=[{"goal_id": "short_1", "target_date": "2027-01-15", "skills": [{"skill_id": "sk_dsa"}]}]))
    agent.handle_turn("S1", SES, "hi")
    card = mb.calls[-1]["messages"][1]["content"]
    assert "study hours per week: 12" in card and "MON 18:00-21:00" in card
    assert "short-term short_1 by 2027-01-15" in card
    for gone in ("CPI", "completed credits", "plan version", "top gaps"):
        assert gone not in card


def test_earlier_tool_results_of_this_session_come_back_as_a_short_note(make_agent):
    agent, _, mb, *_ = make_agent([tools(call("load_skill", {"name": "plan"})),
                                   tools(call("recommendation.get_record", {})), says("You have 94 credits."),
                                   says("As I said, 94.")], gw=_named_gateway())
    agent.handle_turn("S1", SES, "how many credits do I have?")
    agent.handle_turn("S1", SES, "and again?")
    sent = "\n".join(str(m["content"]) for m in mb.calls[-1]["messages"])
    assert "TOOLS ALREADY CALLED EARLIER IN THIS CHAT" in sent and "recommendation.get_record(" in sent
    assert "completed_credits" in sent and "load_skill" not in sent.split("TOOLS ALREADY CALLED")[1].split("END DATA")[0]


def test_a_goal_switch_says_the_goal_is_set_and_offers_to_plan_courses():
    _, lines = catalog.describe("recommendation.switch_goal", {"new_profile_ref": "g_software_sde"})
    assert not any("rebuilt" in x for x in lines)
    done = result_lines("recommendation.switch_goal", {"goal_set": True, "profile_ref": "g_software_sde",
                                                       "plan_stale": True})
    assert done == ["Done: your main goal is now g_software_sde.", "Next step: want me to plan your courses around it?"]


class _RatingGateway:
    """Only recommendation.rating_topics, answering ``skills``."""
    def __init__(self, skills: list[dict]):
        self.skills, self.calls = skills, []

    def tool_specs(self) -> dict:
        return {"recommendation.rating_topics": {"parameters": {"type": "object", "properties": {"student_id": {"type": "string"}},
                                                                "required": ["student_id"]}}}

    def execute(self, tool: str, args: dict) -> dict:
        self.calls.append((tool, args))
        return {"ok": True, "result": {"skills": self.skills, "optional": []}}


def test_a_new_goal_points_to_the_rating_screen_first_when_its_skills_have_topics_to_rate():
    from chat_agent.actions import Actions
    done = ["Done: your main goal is now g_software_sde.", "Next step: want me to plan your courses around it?"]
    gw = _RatingGateway([{"skill_id": "dsa", "name": "Data Structures & Algorithms", "topics": [{"topic_id": "t1"}, {"topic_id": "t2"}]}])
    a = Actions(store=None, gateway=gw, clock=lambda: __import__("datetime").datetime(2027, 1, 5, tzinfo=__import__("datetime").timezone.utc))  # type: ignore[arg-type]
    lines = a._rate_first("S1", done)
    assert gw.calls[0][0] == "recommendation.rating_topics" and gw.calls[0][1]["student_id"] == "S1"
    assert lines[0] == done[0] and "2 topics" in lines[1] and "Data Structures & Algorithms" in lines[1]
    assert "/goals/rate" in lines[1] and "plan your courses" in lines[1]
    # nothing left to rate: the usual next step stays
    assert Actions(store=None, gateway=_RatingGateway([]), clock=lambda: __import__("datetime").datetime(2027, 1, 5, tzinfo=__import__("datetime").timezone.utc))._rate_first("S1", done) == done  # type: ignore[arg-type]
