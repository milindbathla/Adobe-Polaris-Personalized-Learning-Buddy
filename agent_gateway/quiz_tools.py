"""Topic quizzes and booked topic tests for the chat (D132).

The student names a topic; code finds the course topic, then applies the prerequisite rule:
  * the topic's required prerequisites (``kb.topic.prereq_topics``), in stored order, one level;
  * the first one the student has not mastered and that questions can be written on is offered; the student says
    yes (quiz the prerequisite) or no (quiz the topic asked for);
  * no such prerequisite: the topic itself; no questions can be written on it: a related topic of the same course
    (same skill first), else nothing;
  * one topic per quiz, course topics only.

The chat model only passes the student's words and relays the choice; every rule is here, in code. A quiz or a
booked test is accepted only on a topic this plan allows (``NOT_PLANNED`` otherwise), so a model cannot skip the
prerequisite offer. The engines are reached through their service APIs only.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from .registry import Tool, ToolError, ToolRegistry, obj

S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}
SID = {"type": "string", "description": "student id"}
IDS = {"type": "array", "items": S}
TAG = ["quiz"]


def _cfg() -> dict[str, Any]:
    """``topic_quiz`` from config/thresholds.yaml (CLAUDE.md 5)."""
    out = {"max_items": 5, "related_tries": 6, "choose_margin": 0.85, "bloom_level": 2, "format": "mcq_4"}
    try:
        import yaml
        raw = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "thresholds.yaml")
                             .read_text(encoding="utf-8")) or {}
        out.update(raw.get("topic_quiz") or {})
    except (OSError, ValueError):
        pass
    return out


class TopicQuizPlanner:
    """The prerequisite rule over the recommender (topics, prerequisites, mastery) and the assessment engine
    (can questions be written on a syllabus line)."""

    def __init__(self, assessment: Any, recommendation: Any):
        self.a, self.r = assessment, recommendation
        self.prepared: dict[tuple[str, str, str], dict[str, Any]] = {}

    # ------------------------------------------------------------------ pieces
    def _target(self, row: dict[str, Any]) -> Optional[dict[str, Any]]:
        """The topic as a quiz target, or None when no question can be written on it."""
        if not row.get("course_code"):
            return None
        c = self.a.quiz_topic_check(row["course_code"], row["title"], row.get("skill_id") or "")
        if not c.get("syllabus_topic") or not (c.get("bank_questions") or c.get("ready_items")):
            return None
        return {"topic_id": row["topic_id"], "title": row["title"], "course_code": row["course_code"],
                "skill_id": row.get("skill_id"), "syllabus_topic": c["syllabus_topic"],
                "ready_items": c.get("ready_items", 0)}

    def _status(self, sid: str, tid: str) -> dict[str, Any]:
        try:
            return self.r.quiz_topic(sid, tid)
        except Exception as e:  # noqa: BLE001  the recommender's NOT_FOUND / INVALID_REQUEST
            code = getattr(e, "code", "") or ""
            near = self.r.find_topics(sid, tid.replace("_", " "))["hits"][:4] if code == "NOT_FOUND" else []
            raise ToolError("NOT_FOUND" if code == "NOT_FOUND" else "INVALID_REQUEST",
                            f"{e}" + (". Closest course topics: " + "; ".join(
                                f"{h['topic_id']} ({h['title']}, {h['course_code']})" for h in near) if near else
                                       "")) from None

    def _choose(self, sid: str, query: str) -> tuple[Optional[str], Optional[dict[str, Any]]]:
        """One clear course topic for the words, or a reply asking the student to choose."""
        hits = self.r.find_topics(sid, query)["hits"]
        if not hits:
            return None, {"status": "NO_MATCH", "message": f"No course topic matches {query!r}. Ask the student for "
                                                          "the topic or the course it belongs to."}
        top = hits[0]
        close = [h for h in hits[1:] if h["score"] >= top["score"] * float(_cfg()["choose_margin"])
                 and (h["own_course"] or not top["own_course"])]
        if close:
            return None, {"status": "CHOOSE", "choices": [
                {"topic_id": h["topic_id"], "title": h["title"], "course_code": h["course_code"],
                 "course_title": h["course_title"]} for h in [top] + close],
                "message": "Several course topics match. Ask the student which one, naming each with its course, "
                           "then call quiz.plan_topic again with topic_ids=[the chosen one]."}
        return top["topic_id"], None

    # ------------------------------------------------------------------ the plan
    def plan(self, sid: str, query: Optional[str] = None, topic_ids: Optional[list[str]] = None) -> dict[str, Any]:
        cfg = _cfg()
        if topic_ids:
            statuses = [self._status(sid, t) for t in topic_ids]
            # several topics named: the first one not mastered yet, else the first (user decision, D132)
            st = next((s for s in statuses if not s["topic"]["mastered"]), statuses[0])
        elif query and query.strip():
            tid, reply = self._choose(sid, query)
            if reply is not None:
                return reply
            st = self._status(sid, tid)  # type: ignore[arg-type]
        else:
            raise ToolError("INVALID_ARGUMENTS", "give query (the student's words) or topic_ids")
        asked = st["topic"]
        offer = None
        for p in st["prereqs"]:  # one at a time, in stored order: the first unmastered one questions exist for
            if not p["mastered"] and p["course_code"]:
                offer = self._target(p)
                if offer is not None:
                    break
        target = self._target(asked)
        fallback = None
        if target is None:  # nothing to write questions from on the topic: a related topic of its course
            skill = asked.get("skill_id")
            pool = sorted((r for r in st.get("course_topics", []) if not r["mastered"]
                           and r["topic_id"] != (offer or {}).get("topic_id")),
                          key=lambda r: r.get("skill_id") != skill)
            for r in pool[: int(cfg["related_tries"])]:
                target = self._target(r)
                if target is not None:
                    fallback = (f"There are no questions on {asked['title']} yet, so the quiz is on {target['title']}, "
                                f"a related topic of {asked['course_code']}.")
                    break
        base = {"asked_topic": {k: asked[k] for k in ("topic_id", "title", "course_code", "mastery", "mastered")},
                "asked_topic_ids": [asked["topic_id"]]}
        if offer is None and target is None:
            return {**base, "status": "NO_QUESTIONS",
                    "message": f"No questions can be written on {asked['title']} or on the related topics of "
                               f"{asked['course_code']} yet: the question bank has nothing on them. Tell the student."}
        if offer is not None:
            ask = (f"{asked['title']} builds on {offer['title']}, which you haven't mastered yet. "
                   f"Start with {offer['title']} first?")
            if target is None:
                ask += f" (There are no questions on {asked['title']} itself yet.)"
            return {**base, "status": "ASK", "ask": ask, "target_if_yes": offer, "target_if_no": target,
                    "fallback_note": fallback,
                    "next": "Show `ask` to the student word for word and wait. Yes: use target_if_yes. No: use "
                            "target_if_no (null: no quiz). Pass asked_topic_ids and the chosen topic_id."}
        return {**base, "status": "READY", "target": target, "fallback_note": fallback,
                "next": "Use target: pass asked_topic_ids and target.topic_id."}

    def allowed(self, sid: str, asked_topic_ids: list[str], topic_id: str) -> dict[str, Any]:
        """The target for topic_id if the plan for the asked topics allows it, else NOT_PLANNED."""
        if not asked_topic_ids:
            raise ToolError("INVALID_ARGUMENTS", "asked_topic_ids is required: the topics the student named")
        p = self.plan(sid, topic_ids=asked_topic_ids)
        options = [t for t in (p.get("target"), p.get("target_if_yes"), p.get("target_if_no")) if t]
        hit = next((t for t in options if t["topic_id"] == topic_id), None)
        if hit is None:
            raise ToolError("NOT_PLANNED", f"{topic_id} is not what the plan for {asked_topic_ids} allows "
                                           f"({[t['topic_id'] for t in options] or 'nothing'}). Call quiz.plan_topic "
                                           "first and use its target.")
        return hit

    @staticmethod
    def cells(t: dict[str, Any]) -> list[dict[str, Any]]:
        """The blueprint cells that write a topic quiz's questions (quiz-builder passes them on unchanged)."""
        cfg = _cfg()
        return [{"skill": t["skill_id"], "bloom_level": int(cfg["bloom_level"]), "format": cfg["format"],
                 "course_code": t["course_code"], "topics": [t["syllabus_topic"]], "count": int(cfg["max_items"]),
                 "reason": f"topic quiz on {t['title']}"}]

    # ------------------------------------------------------------------ a repeating quiz
    def pick(self, sid: str, studied: list[str]) -> dict[str, Any]:
        """The topic for one occurrence of a repeating quiz, chosen when it runs (no model): topics studied since the
        last quiz (``studied``, most recent first), weakest mastery first; if none, the weakest not-yet-completed topic
        of the student's committed skills. The chosen topic goes through the same prerequisite plan as a typed one."""
        cfg = _cfg()
        tries = 2 * int(cfg["related_tries"])

        def weakest(ids: list[str]) -> list[str]:
            rows = []
            for tid in dict.fromkeys(ids):
                try:
                    t = self.r.quiz_topic(sid, tid)["topic"]
                except Exception:  # noqa: BLE001  not a course topic (a workbook topic is not quizzed this way)
                    continue
                if not t["mastered"]:
                    rows.append(t)
            return [t["topic_id"] for t in sorted(rows, key=lambda t: t["mastery"])]  # stable: recent first on ties

        source, order = "studied", weakest(studied)
        if not order:
            source = "goal"
            goal = [t["topic_id"] for k in self.r.get_skill_progress(sid)["skills"] for t in k["topics"]
                    if not t["completed"]]
            order = weakest(goal)
        for tid in order[:tries]:
            p = self.plan(sid, topic_ids=[tid])
            if p["status"] in ("READY", "ASK"):
                return {**p, "picked_from": source}
        return {"status": "NO_TOPIC", "message": "No topic of the student's studied work or goal has questions to "
                                                 "quiz on yet. Tell the student."}

    def ensure_questions(self, sid: str, t: dict[str, Any]) -> dict[str, Any]:
        """Start writing questions for a topic that has too few ready (a background job); no model is asked here."""
        out: dict[str, Any] = {"ready": int(t.get("ready_items") or 0)}
        if out["ready"] < int(_cfg()["max_items"]):
            try:
                bp = self.a.build_blueprint(sid, "quiz", self.cells(t))
                out["job_id"] = self.a.generate_items(sid, bp["slots"])["job_id"]
            except Exception as e:  # noqa: BLE001  the quiz can still run; questions are then written at its start
                out["not_started"] = f"{getattr(e, 'code', type(e).__name__)}: {e}"[:200]
        return out

    # ------------------------------------------------------------------ quiz now
    def start(self, sid: str, asked_topic_ids: list[str], topic_id: str) -> dict[str, Any]:
        cfg = _cfg()
        t = self.allowed(sid, asked_topic_ids, topic_id)
        rows = self.a.list_items(None, "validated", None, t["course_code"], None, 1000,
                                 topic=t["syllabus_topic"])["items"]
        mine_first = sorted(rows, key=lambda r: (r.get("student_id") not in (sid, None), r["item_id"]))
        ids = [r["item_id"] for r in mine_first][: int(cfg["max_items"])]
        if not ids:
            return {"status": "NEEDS_QUESTIONS", "topic": t, "cells": self.cells(t),
                    "next": "No questions are ready on this topic. Spawn quiz-builder (background) with these cells; "
                            "when it is done, call quiz.start_topic_quiz again with the same arguments."}
        s = self.a.start_session(sid, "quiz", ids, max_items=len(ids), skill=t["skill_id"])
        out = {"status": "STARTED", "topic": t, **s, "next": "assessment.next_item"}
        if len(ids) < int(cfg["max_items"]):
            out["note"] = (f"Only {len(ids)} question{'s are' if len(ids) > 1 else ' is'} ready on {t['title']}, "
                           f"so this quiz has {len(ids)}.")
        return out


FREQUENCIES = {"daily": "FREQ=DAILY", "weekly": "FREQ=WEEKLY", "biweekly": "FREQ=WEEKLY;INTERVAL=2",
               "monthly": "FREQ=MONTHLY"}
RECURRING = "recurring_quiz"


def series_rule(frequency: str, start: str, until: Optional[str], weeks: int) -> str:
    """The RRULE of a repeating quiz. It always ends: ``until`` (a date) or ``weeks`` after the first one."""
    f = FREQUENCIES.get(str(frequency).lower())
    if f is None:
        raise ToolError("INVALID_ARGUMENTS", f"frequency must be one of {sorted(FREQUENCIES)}")
    first = datetime.fromisoformat(start)
    try:
        last = datetime.fromisoformat(until) if until else first + timedelta(weeks=weeks)
    except ValueError:
        raise ToolError("INVALID_ARGUMENTS", "until must be an ISO date, e.g. 2027-03-31") from None
    if last.date() < first.date():
        raise ToolError("INVALID_ARGUMENTS", "until is before the first quiz")
    return f"{f};UNTIL={last:%Y%m%d}"


def _now(a: dict[str, Any]) -> datetime:
    try:
        return datetime.fromisoformat(a["now"])
    except (KeyError, ValueError):
        raise ToolError("INVALID_ARGUMENTS", "now must be ISO-8601 with an offset") from None


def _end(start: str, minutes: int) -> str:
    st = datetime.fromisoformat(start)
    return (st + timedelta(minutes=int(minutes))).isoformat()


def add_to_quizzes(pl: TopicQuizPlanner, workbook: Any, a: dict[str, Any]) -> dict[str, Any]:
    """The planned quiz as an entry in the student's Quizzes tab. No question is written or served here: the student
    generates and takes it there. One open entry per topic; asking again only moves its date."""
    sid = a["student_id"]
    t = pl.allowed(sid, a["asked_topic_ids"], a["topic_id"])
    rows = workbook.list_assignments(sid, kind="quiz", limit=500)["assignments"]
    found = next((r for r in rows if r["status"] in ("todo", "in_progress") and r["course_code"] == t["course_code"]
                  and (r.get("extra") or {}).get("topic") == t["syllabus_topic"]), None)
    title = f"{t['title']} ({t['course_code']})"[:200]
    where = "Workbook > Quizzes"
    if found and not a.get("due_at"):
        return {"status": "ALREADY_THERE", "assignment_id": found["assignment_id"], "title": found["title"],
                "where": where}
    saved = workbook.save_assignment(
        sid, title, "quiz", assignment_id=found["assignment_id"] if found else None, course_code=t["course_code"],
        skill_id=t["skill_id"], due_at=a.get("due_at"), quiz_format="mixed", topic=t["syllabus_topic"], actor="agent",
        idem_key=a.get("idem_key"),
        now=a.get("now"))
    return {"status": "ADDED", "assignment_id": saved["assignment_id"], "title": title, "due_at": a.get("due_at"),
            "where": where}


def register_quiz(reg: ToolRegistry, assessment: Any, recommendation: Any, calendar: Any = None,
                  workbook: Any = None) -> TopicQuizPlanner:
    pl = TopicQuizPlanner(assessment, recommendation)
    reg.add(Tool("quiz.plan_topic", "Read only, no model. The topic quiz plan (D132): give the student's words "
                 "(query) or course topic ids (topic_ids, from an earlier plan's choices or a calendar test's links). "
                 "status: CHOOSE (ask the student which topic), NO_MATCH, NO_QUESTIONS, ASK (show `ask` word for "
                 "word: a prerequisite is offered first; yes = target_if_yes, no = target_if_no) or READY (target). "
                 "Always call this before a quiz or a test on a course topic.",
                 obj({"student_id": SID, "query": S, "topic_ids": IDS}, ["student_id"]),
                 lambda a: pl.plan(a["student_id"], a.get("query"), a.get("topic_ids")), tags=TAG))
    reg.add(Tool("quiz.start_topic_quiz", "Start a quiz on one course topic the plan allows (topic_id = the plan's "
                 "target, target_if_yes or target_if_no; asked_topic_ids = the plan's asked_topic_ids). STARTED: "
                 "serve with assessment.next_item. NEEDS_QUESTIONS: spawn quiz-builder with `cells`, then call again. "
                 "NOT_PLANNED: call quiz.plan_topic first.",
                 obj({"student_id": SID, "asked_topic_ids": IDS, "topic_id": S},
                     ["student_id", "asked_topic_ids", "topic_id"]),
                 lambda a: pl.start(a["student_id"], a["asked_topic_ids"], a["topic_id"]), mutates=True, tags=TAG))
    if workbook is not None:
        reg.add(Tool("quiz.add_topic_quiz", "Put a quiz on one course topic the plan allows into the student's "
                     "Quizzes tab (Workbook > Quizzes); the student generates and takes it there. asked_topic_ids and "
                     "topic_id as in the plan; due_at optional, ISO-8601 with offset. status ADDED or ALREADY_THERE.",
                     obj({"student_id": SID, "asked_topic_ids": IDS, "topic_id": S, "due_at": S, "idem_key": S,
                          "now": S}, ["student_id", "asked_topic_ids", "topic_id"]),
                     lambda a: add_to_quizzes(pl, workbook, a), mutates=True, tags=TAG))
    if calendar is not None:
        def ask_cal(tool: str, args: dict[str, Any]) -> dict[str, Any]:
            out = calendar.router.execute_tool(tool, args)
            if not out.get("ok"):
                raise ToolError(out.get("error") or "INVALID_REQUEST", out.get("message") or "calendar refused")
            return out

        def studied(sid: str, since: datetime, until: datetime) -> list[str]:
            """Topics of the study blocks the student finished in the window, most recent first."""
            evs = ask_cal("calendar.query", {"student_id": sid, "from": since.isoformat(), "to": until.isoformat(),
                                             "types": ["STUDY_BLOCK"], "status": "DONE"}).get("events", [])
            return [t for e in sorted(evs, key=lambda e: e["start"], reverse=True)
                    for t in (e.get("links") or {}).get("topic_ids") or []]

        def pick(a: dict[str, Any]) -> dict[str, Any]:
            now = _now(a)
            days = int(_cfg().get("studied_days", 7))
            return pl.pick(a["student_id"], studied(a["student_id"], now - timedelta(days=days), now))

        def prepare(a: dict[str, Any]) -> dict[str, Any]:
            """Questions for the next repeating quiz that starts within ``hours`` (default 24): pick its topic as it
            would be picked then, and write the questions in a background job. Once per occurrence."""
            from dateutil import rrule as _rr
            sid, now = a["student_id"], _now(a)
            horizon = now + timedelta(hours=int(a.get("hours") or 24))
            series = [e for e in ask_cal("calendar.query", {"student_id": sid, "from": now.isoformat(),
                                                            "to": horizon.isoformat(), "types": ["ASSESSMENT"],
                                                            "status": "SCHEDULED"}).get("events", [])
                      if (e.get("links") or {}).get("kind") == RECURRING and e.get("rrule")]
            out = []
            for e in series:
                start = datetime.fromisoformat(e["start"])
                rule = ";".join(p for p in e["rrule"].split(";") if not p.startswith("UNTIL="))  # the query kept it
                due = _rr.rrulestr("RRULE:" + rule, dtstart=start).between(now, horizon, inc=True)
                if not due:
                    continue
                key = (sid, e["event_id"], due[0].isoformat())
                if key in pl.prepared:
                    out.append({"event_id": e["event_id"], "at": due[0].isoformat(), **pl.prepared[key]})
                    continue
                days = int(_cfg().get("studied_days", 7))
                p = pl.pick(sid, studied(sid, now - timedelta(days=days), now))
                t = p.get("target_if_yes") or p.get("target") or p.get("target_if_no")
                info = ({"topic": t["title"], "questions": pl.ensure_questions(sid, t)} if t
                        else {"status": p["status"]})
                pl.prepared[key] = info
                out.append({"event_id": e["event_id"], "at": due[0].isoformat(), **info})
            return {"due": out}

        def book(a: dict[str, Any]) -> dict[str, Any]:
            sid = a["student_id"]
            minutes = int(a.get("minutes") or 30)
            if not 10 <= minutes <= 180:
                raise ToolError("INVALID_ARGUMENTS", "minutes must be 10 to 180")
            try:
                end = _end(a["start"], minutes)
            except ValueError:
                raise ToolError("INVALID_ARGUMENTS", "start must be ISO-8601 with an offset, e.g. "
                                                     "2026-12-11T18:00:00+05:30") from None
            if a.get("frequency"):  # a repeating quiz: the topic is chosen at each one, not now
                ev = {"type": "ASSESSMENT", "subtype": "RECURRING_QUIZ", "title": "Quiz", "start": a["start"],
                      "end": end, "lock": "SOFT",
                      "rrule": series_rule(a["frequency"], a["start"], a.get("until"),
                                           int(_cfg().get("series_weeks", 16))),
                      "links": {"kind": RECURRING}}
                t: Optional[dict[str, Any]] = None
            else:
                if not a.get("asked_topic_ids") or not a.get("topic_id"):
                    raise ToolError("INVALID_ARGUMENTS", "asked_topic_ids and topic_id are required (or give "
                                                         "frequency for a repeating quiz)")
                t = pl.allowed(sid, a["asked_topic_ids"], a["topic_id"])
                ev = {"type": "ASSESSMENT", "subtype": "TOPIC_TEST", "title": f"Test: {t['title']}",
                      "start": a["start"], "end": end, "lock": "SOFT",
                      "links": {"course_code": t["course_code"], "topic_ids": [t["topic_id"]],
                                "skill_ids": [t["skill_id"]] if t["skill_id"] else [], "kind": "topic_test"}}
            if a.get("dry_run"):
                # the preview validates a whole event: fill what the student's real CREATE fills itself
                whole = {**ev, "student_id": sid, "event_id": "evt_preview", "source": "STUDENT",
                         "created_by": "STUDENT"}
                out = ask_cal("calendar.propose_changes", {
                    "student_id": sid, "changes": [{"action": "CREATE", "event_data": whole}], "dry_run": True})
                return {"dry_run": True, "topic": t, "event": ev, "conflicts": out.get("conflicts", [])}
            res = calendar.ask("STUDENT", sid, "USER_DIRECT_EDIT", {"action": "CREATE", "event_data": ev},
                               student_confirmed=True)
            if t is None:  # the questions are written ahead of each occurrence (quiz.prepare_recurring)
                return {**res, "topic": None, "frequency": a["frequency"], "rrule": ev["rrule"]}
            # too few questions ready: start writing them now (a background job), so they are there at the test.
            # The card is applied on the student's tap, with no model running, so code does it, not the agent.
            return {**res, "topic": t, "questions": pl.ensure_questions(sid, t)}

        reg.add(Tool("calendar.book_test", "Book a test on one course topic the plan allows, as an ASSESSMENT event on "
                     "the student's calendar (a card; Undo cancels it). asked_topic_ids and topic_id as for "
                     "quiz.start_topic_quiz; start ISO-8601 with offset; minutes 10-180 (default 30). dry_run=true: "
                     "check only, nothing booked. At the test time, quiz.start_topic_quiz with the event's "
                     "links.topic_ids runs it. REPEATING quiz (\"quiz me every Sunday\"): give frequency (daily, "
                     "weekly, biweekly, monthly) and start (the first one), optionally until (a date; default 16 weeks), "
                     "and leave topic_id and asked_topic_ids out: each quiz picks its topic when it runs "
                     "(quiz.pick_topic), from what the student studied since the last one, weakest first.",
                     obj({"student_id": SID, "asked_topic_ids": IDS, "topic_id": S, "start": S, "minutes": I,
                          "dry_run": B, "frequency": {"type": "string", "enum": sorted(FREQUENCIES)}, "until": S},
                         ["student_id", "start"]),
                     book, mutates=True, tags=["calendar", "quiz"]))
        reg.add(Tool("quiz.pick_topic", "Read only, no model. The topic for a repeating quiz that is running now: the "
                     "topics the student finished studying in the last week, weakest mastery first (else the weakest "
                     "topic of their goal), through the same prerequisite plan as quiz.plan_topic. Returns that plan's "
                     "result (READY or ASK, with asked_topic_ids) plus picked_from (studied or goal), or NO_TOPIC. "
                     "Then go on as after quiz.plan_topic.",
                     obj({"student_id": SID, "now": S}, ["student_id"]), pick, tags=TAG))
        reg.add(Tool("quiz.prepare_recurring", "For code, not the model: writes the questions, in the background, for a "
                     "repeating quiz that starts within the next hours (default 24). Once per occurrence.",
                     obj({"student_id": SID, "now": S, "hours": I}, ["student_id"]), prepare, mutates=True,
                     tags=TAG))
    return pl
