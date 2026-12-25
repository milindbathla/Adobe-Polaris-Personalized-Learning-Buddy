"""Progress lines while a reply is made (chat_agent/progress.py, D182): fixed text, per student, no model."""
from __future__ import annotations

from chat_agent.progress import ROTATE_S, Progress, tool_line, wordings


def test_a_tool_gets_its_own_line_then_its_area_then_a_generic_one():
    assert tool_line("recommendation.get_gaps") == "Checking your skill gaps..."
    assert tool_line("calendar.query") == "Looking at your calendar..."
    assert tool_line("something.new") == "Working on it..."
    assert tool_line("calendar.user_edit", writes=True) == "Preparing a change for you to confirm..."


def test_events_are_numbered_not_repeated_and_read_from_a_point():
    p = Progress(choose=lambda xs: 0)
    p.start("S1", "t1")
    p.say("S1", "think", "Thinking...")
    p.say("S1", "think", "Thinking...")             # the same line twice in a row is one event
    p.say("S1", "tool", "Reading your plan...")
    r = p.read("S1")
    assert r["active"] and r["turn_id"] == "t1" and r["latest"] == "Reading your plan..."
    assert [e["seq"] for e in r["events"]] == [1, 2, 3]
    assert [e["text"] for e in p.read("S1", after=2)["events"]] == ["Reading your plan..."]
    p.end("S1")
    assert not p.read("S1")["active"]


def test_students_do_not_see_each_other_and_a_new_turn_starts_clean():
    p = Progress()
    p.start("S1", "t1")
    assert p.read("S2") == {"active": False, "turn_id": None, "latest": None, "draft": "", "events": []}
    p.end("S1")
    p.start("S1", "t2")
    assert p.read("S1")["turn_id"] == "t2" and len(p.read("S1")["events"]) == 1


def test_a_line_has_several_wordings_and_a_long_step_moves_through_them():
    now = [0.0]
    p = Progress(choose=lambda xs: 0, clock=lambda: now[0])
    p.start("S1", "t1")
    p.say("S1", "think", "Thinking...")
    ws = wordings("Thinking...")
    assert len(ws) > 1 and p.read("S1")["latest"] == ws[0]
    now[0] += ROTATE_S + 0.1
    assert p.read("S1")["latest"] == ws[1]
    assert p.read("S1")["events"][-1]["text"] == ws[0]  # the event keeps the wording it was said with
    picks = set()
    for _ in range(60):  # by default the wording is picked at random
        q = Progress()
        q.start("S1", "t")
        picks.add(q.read("S1")["latest"])
    assert len(picks) > 1 and picks <= set(wordings("Reading your message..."))


def test_the_reply_so_far_shows_while_the_turn_runs_and_not_after():
    p = Progress(choose=lambda xs: 0)
    p.start("S1", "t1")
    p.draft("S1", "Your CPI")
    assert p.read("S1")["draft"] == "Your CPI"
    p.draft("S1", "")                       # a rewrite is coming: hide the first draft
    assert p.read("S1")["draft"] == ""
    p.draft("S1", "Your CPI is 7.8.")
    p.end("S1")
    assert p.read("S1")["draft"] == ""      # the finished reply comes with the turn's answer instead
