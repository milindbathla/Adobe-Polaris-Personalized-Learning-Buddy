"""Reordering and replacing study blocks (agent_gateway/edit_tools.py, D181), on the real calendar."""
from __future__ import annotations

from typing import Any

from agent_gateway.edit_tools import register_edits
from agent_gateway.registry import ToolRegistry

SID = "S1"
DAY = "2026-12-14"


class Rec:
    def __init__(self):
        self.calls: list[tuple[str, Any]] = []

    def quiz_topic(self, sid, tid):
        if tid == "t_python":      # Arrays builds on Python (required, not mastered)
            raise KeyError(tid)
        prereq = {"topic_id": "t_py", "title": "Python", "mastered": False, "course_code": "CS100"}
        return {"topic": {"topic_id": tid, "title": "Arrays", "course_code": "CS210", "skill_id": "sk_dsa"},
                "prereqs": [prereq] if tid == "t_arrays" else [], "first_unmastered": prereq if tid == "t_arrays" else None}

    def update_preferences(self, sid, patch, reject_items=None, unreject_items=None, completed_items=None, now=None,
                           replan=True):
        self.calls.append(("reject", reject_items, replan))

    def add_short_goal(self, sid, goal_id, skills, target_date, now=None, replan=True):
        self.calls.append(("goal", goal_id, replan))

    def replan(self, sid, event, now=None, dry_run=False, include_plan=True):
        self.calls.append(("replan", event))
        return {"committed": True}


def _block(cal, eid, title, start, end, **links):
    return cal.ask("STUDENT", SID, "USER_DIRECT_EDIT", {"action": "CREATE", "event_data": {
        "event_id": eid, "type": "STUDY_BLOCK", "title": title, "start": f"{DAY}T{start}:00+05:30",
        "end": f"{DAY}T{end}:00+05:30", "links": links}}, student_confirmed=True)


def _times(cal, eid):
    ev = cal.service.store.get_active_event(SID, eid)
    return ev.start.strftime("%H:%M"), ev.end.strftime("%H:%M")


def _reg(cal, rec):
    reg = ToolRegistry(None)
    register_edits(reg, rec, cal)
    return reg


def test_two_blocks_swap_places_and_nothing_replans_between_the_moves(calendar):
    _block(calendar, "e_py", "Python", "18:00", "19:00")
    _block(calendar, "e_ar", "Arrays", "19:00", "20:30")
    reg, args = _reg(calendar, Rec()), {"student_id": SID, "event_ids": ["e_ar", "e_py"]}
    prev = reg.execute("calendar.reorder_blocks", {**args, "dry_run": True}, caller="test")["result"]
    assert prev["before_order"] == ["e_py", "e_ar"] and _times(calendar, "e_py") == ("18:00", "19:00")  # nothing moved
    out = reg.execute("calendar.reorder_blocks", args, caller="test")
    assert out["ok"], out
    assert _times(calendar, "e_ar") == ("18:00", "19:30")       # it keeps its own length
    assert _times(calendar, "e_py") == ("19:30", "20:30")       # and the one after starts when it ends: no overlap
    undo = reg.execute("calendar.reorder_blocks", {"student_id": SID, "event_ids": out["result"]["before_order"]},
                       caller="test")
    assert undo["ok"] and _times(calendar, "e_py")[0] == "18:00"


def test_a_block_that_is_not_there_or_not_a_study_block_is_refused(calendar):
    _block(calendar, "e_py", "Python", "18:00", "19:00")
    reg = _reg(calendar, Rec())
    assert not reg.execute("calendar.reorder_blocks", {"student_id": SID, "event_ids": ["e_py", "nope"]},
                           caller="test")["ok"]
    assert not reg.execute("calendar.reorder_blocks", {"student_id": SID, "event_ids": ["e_py"]}, caller="test")["ok"]


def test_replace_with_a_topic_drops_the_item_swaps_the_block_and_replans_once(calendar):
    _block(calendar, "e_py", "Python", "18:00", "19:00", ref_id="item_py")
    rec = Rec()
    out = _reg(calendar, rec).execute("calendar.replace_block", {"student_id": SID, "event_id": "e_py",
                                                                 "topic_id": "t_arrays"}, caller="test")
    assert out["ok"], out
    assert calendar.service.store.get_active_event(SID, "e_py").status.value == "CANCELLED"
    new = [e for e in calendar.service.store.query(student_id=SID, include_seeds=False) if e.title == "Study: Arrays"]
    assert len(new) == 1 and new[0].start.strftime("%H:%M") == "18:00" and new[0].links.topic_ids == ["t_arrays"]
    assert rec.calls == [("reject", ["item_py"], False), ("replan", "calendar.changed")]


def test_replace_with_a_new_subject_becomes_a_short_goal_and_one_replan(calendar):
    _block(calendar, "e_py", "Python", "18:00", "19:00")
    rec = Rec()
    out = _reg(calendar, rec).execute("calendar.replace_block", {
        "student_id": SID, "event_id": "e_py", "skills": [{"skill_id": "sk_sql", "target_level": 2}],
        "target_date": "2027-01-15"}, caller="test")
    assert out["ok"] and out["result"]["mode"] == "goal"
    assert [c[0] for c in rec.calls] == ["goal", "replan"] and rec.calls[0][2] is False
    assert not _reg(calendar, rec).execute("calendar.replace_block", {"student_id": SID, "event_id": "e_py"},
                                           caller="test")["ok"]


def test_reorder_notes_a_topic_put_before_a_prerequisite_it_builds_on(calendar):
    _block(calendar, "e_py", "Python", "18:00", "19:00", topic_ids=["t_py"])
    _block(calendar, "e_ar", "Arrays", "19:00", "20:00", topic_ids=["t_arrays"])
    reg = _reg(calendar, Rec())
    swap = reg.execute("calendar.reorder_blocks", {"student_id": SID, "event_ids": ["e_ar", "e_py"], "dry_run": True},
                       caller="test")["result"]["lines"]
    assert any(l.startswith("Note: Arrays builds on Python") for l in swap)
    keep = reg.execute("calendar.reorder_blocks", {"student_id": SID, "event_ids": ["e_py", "e_ar"], "dry_run": True},
                       caller="test")["result"]["lines"]
    assert not any(l.startswith("Note:") for l in keep)           # the order was not turned round
    rep = reg.execute("calendar.replace_block", {"student_id": SID, "event_id": "e_py", "topic_id": "t_arrays",
                                                 "dry_run": True}, caller="test")["result"]["lines"]
    assert any("builds on Python" in l for l in rep)
