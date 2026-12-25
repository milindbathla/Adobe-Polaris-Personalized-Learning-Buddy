"""Two edits of the student's study blocks that are one change, not several (D181).

``calendar.reorder_blocks``: put study blocks in a new order. The blocks keep their lengths and take the earliest slots
in the order given. All the moves are made first, with the calendar's replan listener holding its replans, and the
plan is rebuilt once when they are done, so no block is re-placed or re-numbered between two moves.

``calendar.replace_block``: "instead of X, study Y". X's plan item is dropped and its block cancelled; Y is a block of
the same time on a known course topic (``topic_id``), or, for a new subject, a short-term goal (``skills``,
``target_date``) the planner places. Then one replan.
"""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime
from typing import Any

from .registry import Tool, ToolError, ToolRegistry, obj

S = {"type": "string"}
B = {"type": "boolean"}
SID = {"type": "string", "description": "student id"}


def _when(dt: datetime) -> str:
    return f"{dt:%a} {dt.day} {dt:%b}, {dt:%H:%M}"


def register_edits(reg: ToolRegistry, recommendation: Any, calendar: Any) -> None:
    store = calendar.service.store

    def held(sid: str, replan_after: bool):
        """The calendar's replan listener holds its replans while a tool makes several edits."""
        lst = calendar.replan_listener
        return lst.batch(sid, replan_after) if lst is not None else nullcontext()

    def block(sid: str, event_id: str) -> Any:
        ev = store.get_active_event(sid, event_id)
        if ev is None:
            raise ToolError("NOT_FOUND", f"no calendar event {event_id!r}; read the calendar for its id")
        if ev.type.value != "STUDY_BLOCK" or ev.status.value != "SCHEDULED":
            raise ToolError("INVALID_ARGUMENTS", f"{ev.title!r} is not a study block still to do")
        return ev

    def move(sid: str, ev: Any, start: datetime, end: datetime) -> None:
        res = calendar.ask("STUDENT", sid, "USER_DIRECT_EDIT", {"action": "MOVE", "event_id": ev.event_id,
                                                                "patch": {"start": start.isoformat(),
                                                                          "end": end.isoformat()}},
                           student_confirmed=True)
        if not res.get("ok", True):
            raise ToolError(res.get("error") or "INVALID_REQUEST", res.get("message") or "calendar refused the move")

    def topics(sid: str, ev: Any) -> list[dict[str, Any]]:
        """The course topics a block is linked to, with their required prerequisites (information only)."""
        out = []
        for tid in (ev.links.topic_ids if ev.links else []):
            try:
                out.append(recommendation.quiz_topic(sid, tid))
            except Exception:  # noqa: BLE001  not a course topic
                continue
        return out

    def order_notes(sid: str, before: list[Any], after: list[Any]) -> list[str]:
        """A topic now studied before a required prerequisite the student has not mastered. Only pairs the move turned
        round; the student may not know it is a prerequisite, and may still go ahead."""
        pos = {e.event_id: i for i, e in enumerate(before)}
        notes = []
        for i, a in enumerate(after):
            for b in after[i + 1:]:
                if pos[a.event_id] < pos[b.event_id]:
                    continue
                for st in topics(sid, a):
                    need = {p["topic_id"]: p for p in st["prereqs"] if not p["mastered"]}
                    for tb in (b.links.topic_ids if b.links else []):
                        if tb in need:
                            notes.append(f"Note: {st['topic']['title']} builds on {need[tb]['title']}, which you "
                                         "haven't mastered yet, and it would now come first.")
        return notes

    def reorder(a: dict[str, Any]) -> dict[str, Any]:
        sid, ids = a["student_id"], list(dict.fromkeys(a["event_ids"]))
        if not 2 <= len(ids) <= 6:
            raise ToolError("INVALID_ARGUMENTS", "give 2 to 6 different study blocks, in the order they should now run")
        evs = [block(sid, i) for i in ids]
        before = [e.event_id for e in sorted(evs, key=lambda e: e.start)]
        slots, moves, prev_end = sorted(e.start for e in evs), [], None
        for slot, e in zip(slots, evs):  # the earliest slot to the first named; never overlapping the one before
            start = slot if prev_end is None or slot >= prev_end else prev_end
            end = start + (e.end - e.start)
            moves.append((e, start, end))
            prev_end = end
        view = [{"event_id": e.event_id, "title": e.title, "start": s.isoformat(), "end": en.isoformat()}
                for e, s, en in moves]
        lines = [f"{e.title}: {_when(s)}" for e, s, _ in moves]
        lines += order_notes(sid, sorted(evs, key=lambda e: e.start), [m[0] for m in moves])
        if a.get("dry_run"):
            return {"dry_run": True, "moves": view, "before_order": before, "lines": lines}
        with held(sid, replan_after=True):  # every move first, then one replan
            for e, s, en in moves:
                if s != e.start:
                    move(sid, e, s, en)
        return {"moves": view, "before_order": before, "lines": lines}

    def replace(a: dict[str, Any]) -> dict[str, Any]:
        sid = a["student_id"]
        ev = block(sid, a["event_id"])
        topic = None
        if a.get("topic_id"):
            try:
                full = recommendation.quiz_topic(sid, a["topic_id"])
                topic = {**full["topic"], "first_unmastered": full.get("first_unmastered")}
            except Exception as e:  # noqa: BLE001  the recommender's NOT_FOUND / INVALID_REQUEST
                raise ToolError("NOT_FOUND", f"{e}") from None
        elif not (a.get("skills") and a.get("target_date")):
            raise ToolError("INVALID_ARGUMENTS", "give topic_id (a course topic) or skills and target_date (a new "
                                                 "subject: it becomes a short-term goal)")
        ref = (ev.links.ref_id if ev.links else None)
        lines = [f"Drop: {ev.title}, {_when(ev.start)}"]
        lines.append(f"Study instead: {topic['title']} ({topic['course_code']}), the same time" if topic else
                     f"Study instead: {', '.join(k['skill_id'] for k in a['skills'])} as a short-term goal by "
                     f"{a['target_date']}; the planner finds the time")
        if topic and topic.get("first_unmastered"):
            lines.append(f"Note: {topic['title']} builds on {topic['first_unmastered']['title']}, which you haven't "
                         "mastered yet.")
        if a.get("dry_run"):
            return {"dry_run": True, "lines": lines, "drops": ev.title}
        now = a.get("now")
        if ref:  # the planner would put the dropped item back at the next replan
            recommendation.update_preferences(sid, {}, reject_items=[ref], now=now, replan=False)
        with held(sid, replan_after=False):  # the listener holds its replans; this is the one replan
            calendar.ask("STUDENT", sid, "USER_DIRECT_EDIT", {"action": "CANCEL", "event_id": ev.event_id,
                                                              "reason": "replaced by the student"}, student_confirmed=True)
            if topic:
                calendar.ask("STUDENT", sid, "USER_DIRECT_EDIT", {"action": "CREATE", "event_data": {
                    "type": "STUDY_BLOCK", "title": f"Study: {topic['title']}", "start": ev.start.isoformat(),
                    "end": ev.end.isoformat(), "lock": "SOFT",
                    "links": {"course_code": topic["course_code"], "topic_ids": [topic["topic_id"]],
                              "skill_ids": [topic["skill_id"]] if topic.get("skill_id") else []}}},
                             student_confirmed=True)
            else:
                recommendation.add_short_goal(sid, a.get("goal_id") or f"short_replace_{ev.start:%Y%m%d%H%M}", a["skills"],
                                              a["target_date"], now, replan=False)
            plan = recommendation.replan(sid, "calendar.changed", now, False, False)  # the one replan
        return {"lines": lines, "replan": plan, "dropped_ref": ref, "mode": "topic" if topic else "goal"}

    reg.add(Tool("calendar.reorder_blocks", "Put study blocks in a new order (\"arrays first, then python\"): "
                 "event_ids = the blocks in the order they should now run; they keep their lengths and take the "
                 "earliest slots of the group. One card; all moves are made, then the plan is rebuilt once. Use this "
                 "for a swap, never two separate moves. dry_run=true: preview only.",
                 obj({"student_id": SID, "event_ids": {"type": "array", "items": S}, "dry_run": B},
                     ["student_id", "event_ids"]), reorder, mutates=True, tags=["calendar"]))
    reg.add(Tool("calendar.replace_block", "\"Instead of X, study Y\": drops study block event_id (its plan item is "
                 "not recommended again) and puts Y in its place: topic_id = a course topic (a block of the same time), "
                 "or, for a subject that is not a course topic, skills [{skill_id, target_level}] and target_date "
                 "(YYYY-MM-DD) for a short-term goal the planner places. One card, one replan. dry_run=true: "
                 "preview only.",
                 obj({"student_id": SID, "now": S, "event_id": S, "topic_id": S, "dry_run": B,
                      "skills": {"type": "array", "items": obj({"skill_id": S, "target_level": {"type": "number"}},
                                                                ["skill_id", "target_level"])},
                      "target_date": S, "goal_id": S}, ["student_id", "event_id"]),
                 replace, mutates=True, tags=["calendar"]))
