"""Topic quizzes and booked topic tests (agent_gateway/quiz_tools.py, D132): the prerequisite rule is code.

The recommender (topics, prerequisites, mastery) and the assessment engine (bank questions, items, sessions, jobs)
are faked; the calendar is a fake router. No model, no database."""
from __future__ import annotations

from typing import Any

import pytest

from agent_gateway.quiz_tools import TopicQuizPlanner, add_to_quizzes, register_quiz
from agent_gateway.registry import ToolRegistry

SID = "S1"


class Rec:
    """Course CHE213: pipe flow needs bernoulli then viscosity (in that order); nozzle is a related topic."""

    def __init__(self, mastered=(), course=None):
        self.mastered = set(mastered)
        self.topics = {"t_pipe": ("Pipe Flow", "CHE213", "sk_fluid", ["t_bern", "t_visc"]),
                       "t_bern": ("Bernoulli", "CHE213", "sk_fluid", []),
                       "t_visc": ("Viscosity", "CHE213", "sk_fluid", []),
                       "t_nozzle": ("Nozzles", "CHE213", "sk_fluid", []),
                       "t_other": ("Other", "CHE213", "sk_other", []),
                       "wb_x": ("Workbook", None, "nc_x", [])}

    def _row(self, tid):
        title, course, skill, _ = self.topics[tid]
        return {"topic_id": tid, "title": title, "course_code": course, "skill_id": skill,
                "mastery": 0.9 if tid in self.mastered else 0.1, "mastered": tid in self.mastered}

    def quiz_topic(self, sid, tid):
        from recommendation_system.src.service import RecServiceError
        if tid not in self.topics:
            raise RecServiceError("NOT_FOUND", f"no topic {tid!r}")
        if not self.topics[tid][1]:
            raise RecServiceError("INVALID_REQUEST", f"{tid} is not a course topic")
        prereqs = [self._row(p) for p in self.topics[tid][3]]
        return {"topic": self._row(tid), "prereqs": prereqs,
                "course_topics": [self._row(x) for x in sorted(self.topics) if x != tid
                                  and self.topics[x][1] == self.topics[tid][1]]}

    def find_topics(self, sid, query, limit=5):
        q = query.lower()
        hits = [{"topic_id": t, "title": v[0], "course_code": v[1], "course_title": "Fluids", "skill_id": v[2],
                 "score": 1.0, "own_course": True} for t, v in self.topics.items() if v[1] and v[0].lower() in q]
        return {"hits": hits}


class Assess:
    def __init__(self, bank=None, items=None):
        self.bank = bank if bank is not None else {"Pipe Flow": 3, "Bernoulli": 3, "Viscosity": 3, "Nozzles": 3}
        self.items = items or {}      # syllabus line -> item ids
        self.sessions, self.jobs = [], []

    def quiz_topic_check(self, course, topic, skill=""):
        return {"syllabus_topic": topic, "bank_questions": self.bank.get(topic, 0),
                "ready_items": len(self.items.get(topic, []))}

    def list_items(self, sid, status, skill, course, at, limit, topic=None):
        return {"items": [{"item_id": i, "student_id": None} for i in self.items.get(topic, [])]}

    def start_session(self, sid, at, ids, max_items=None, skill=None):
        self.sessions.append((at, ids, skill))
        return {"session_id": "sess-1", "pool_size": len(ids)}

    def build_blueprint(self, sid, at, cells):
        return {"slots": [dict(cells[0], topic=cells[0]["topics"][0])] * cells[0]["count"]}

    def generate_items(self, sid, slots):
        self.jobs.append(slots)
        return {"job_id": "job-1"}


def plan(rec=None, assess=None, **kw):
    return TopicQuizPlanner(assess or Assess(), rec or Rec()).plan(SID, **kw)


# ---------------------------------------------------------------- the prerequisite rule
def test_the_first_unmastered_prerequisite_is_offered_with_a_question_written_by_code():
    p = plan(query="quiz me on pipe flow")
    assert p["status"] == "ASK" and p["target_if_yes"]["topic_id"] == "t_bern"
    assert p["target_if_no"]["topic_id"] == "t_pipe" and p["asked_topic_ids"] == ["t_pipe"]
    assert p["ask"] == "Pipe Flow builds on Bernoulli, which you haven't mastered yet. Start with Bernoulli first?"


def test_a_mastered_prerequisite_is_skipped_and_the_next_one_offered():
    assert plan(Rec(mastered={"t_bern"}), topic_ids=["t_pipe"])["target_if_yes"]["topic_id"] == "t_visc"


def test_all_prerequisites_mastered_goes_straight_to_the_topic():
    p = plan(Rec(mastered={"t_bern", "t_visc"}), topic_ids=["t_pipe"])
    assert p["status"] == "READY" and p["target"]["topic_id"] == "t_pipe"


def test_a_prerequisite_with_no_bank_questions_is_skipped():
    p = plan(assess=Assess(bank={"Pipe Flow": 3, "Viscosity": 3}), topic_ids=["t_pipe"])
    assert p["target_if_yes"]["topic_id"] == "t_visc"


def test_no_questions_on_the_topic_falls_back_to_a_related_topic_of_its_course():
    p = plan(Rec(mastered={"t_bern", "t_visc"}), Assess(bank={"Nozzles": 2}), topic_ids=["t_pipe"])
    assert p["status"] == "READY" and p["target"]["topic_id"] == "t_nozzle" and "Nozzles" in p["fallback_note"]


def test_nothing_quizzable_says_so():
    assert plan(assess=Assess(bank={}), topic_ids=["t_pipe"])["status"] == "NO_QUESTIONS"


def test_several_topics_named_use_the_first_not_mastered():
    p = plan(Rec(mastered={"t_nozzle"}), topic_ids=["t_nozzle", "t_bern"])
    assert p["asked_topic_ids"] == ["t_bern"] and p["target"]["topic_id"] == "t_bern"


def test_unknown_and_workbook_topics_are_refused():
    from agent_gateway.registry import ToolError
    with pytest.raises(ToolError, match="NOT_FOUND|no topic"):
        plan(topic_ids=["t_nope"])
    with pytest.raises(ToolError, match="not a course topic"):
        plan(topic_ids=["wb_x"])


def test_no_match_and_a_choice_between_close_matches():
    assert plan(query="thermo")["status"] == "NO_MATCH"

    class Two(Rec):
        def find_topics(self, sid, query, limit=5):
            row = {"course_title": "", "skill_id": "sk_fluid", "score": 1.0, "own_course": True}
            return {"hits": [{**row, "topic_id": "t_pipe", "title": "Pipe Flow", "course_code": "CHE213"},
                             {**row, "topic_id": "t_nozzle", "title": "Nozzles", "course_code": "CHE213"}]}
    p = plan(Two(), query="flow")
    assert p["status"] == "CHOOSE" and [c["topic_id"] for c in p["choices"]] == ["t_pipe", "t_nozzle"]


# ---------------------------------------------------------------- starting the quiz: only on a planned topic
def test_a_quiz_starts_only_on_a_topic_the_plan_allows():
    a = Assess(items={"Bernoulli": ["i1", "i2"]})
    pl = TopicQuizPlanner(a, Rec())
    out = pl.start(SID, ["t_pipe"], "t_bern")                       # the offered prerequisite: allowed
    assert out["status"] == "STARTED" and a.sessions == [("quiz", ["i1", "i2"], "sk_fluid")]
    from agent_gateway.registry import ToolError
    with pytest.raises(ToolError, match="not what the plan"):
        pl.start(SID, ["t_pipe"], "t_nozzle")                       # not offered: refused, no session
    assert len(a.sessions) == 1


def test_no_ready_questions_returns_the_cells_to_write_them():
    out = TopicQuizPlanner(Assess(), Rec()).start(SID, ["t_pipe"], "t_pipe")
    assert out["status"] == "NEEDS_QUESTIONS"
    assert out["cells"][0]["topics"] == ["Pipe Flow"] and out["cells"][0]["course_code"] == "CHE213"


# ---------------------------------------------------------------- booking a test
class Cal:
    def __init__(self):
        self.created: list[dict[str, Any]] = []
        self.router = self

    def execute_tool(self, name, args):
        assert name == "calendar.propose_changes" and args["dry_run"] is True
        return {"ok": True, "conflicts": [{"description": "clashes with Lab"}]}

    def ask(self, caller, sid, intent, payload, student_confirmed=False):
        assert (caller, intent, student_confirmed) == ("STUDENT", "USER_DIRECT_EDIT", True)
        self.created.append(payload["event_data"])
        return {"ok": True, "data": {"event_id": "evt_1", "event": payload["event_data"]}}


def _registry(assess, cal):
    reg = ToolRegistry(None)
    register_quiz(reg, assess, Rec(), cal)
    return reg


def test_book_test_dry_run_checks_and_books_nothing():
    cal = Cal()
    out = _registry(Assess(), cal).execute("calendar.book_test", {
        "student_id": SID, "asked_topic_ids": ["t_pipe"], "topic_id": "t_bern",
        "start": "2026-12-11T18:00:00+05:30", "dry_run": True}, caller="test")
    assert out["ok"] and out["result"]["conflicts"] and not cal.created


def test_book_test_dry_run_passes_the_real_calendars_event_check(calendar):
    """The preview is validated as a whole CalendarEvent: it needs the fields the real write fills itself."""
    args = {"student_id": SID, "asked_topic_ids": ["t_pipe"], "topic_id": "t_bern",
            "start": "2026-12-11T18:00:00+05:30", "dry_run": True}
    out = _registry(Assess(), calendar).execute("calendar.book_test", args, caller="test")
    assert out["ok"], out
    assert out["result"]["event"]["title"] == "Test: Bernoulli"
    assert not calendar.service.store.query(student_id=SID, include_seeds=False)  # nothing booked


def test_book_test_creates_a_topic_assessment_and_starts_writing_its_questions():
    cal, a = Cal(), Assess()
    out = _registry(a, cal).execute("calendar.book_test", {
        "student_id": SID, "asked_topic_ids": ["t_pipe"], "topic_id": "t_bern",
        "start": "2026-12-11T18:00:00+05:30", "minutes": 30}, caller="test")
    ev = cal.created[0]
    assert out["ok"] and ev["type"] == "ASSESSMENT" and ev["title"] == "Test: Bernoulli"
    assert ev["end"] == "2026-12-11T18:30:00+05:30" and ev["links"]["topic_ids"] == ["t_bern"]
    assert out["result"]["questions"]["job_id"] == "job-1" and a.jobs[0][0]["topic"] == "Bernoulli"


def test_book_test_refuses_a_topic_the_plan_does_not_allow():
    cal = Cal()
    out = _registry(Assess(), cal).execute("calendar.book_test", {
        "student_id": SID, "asked_topic_ids": ["t_pipe"], "topic_id": "t_other",
        "start": "2026-12-11T18:00:00+05:30"}, caller="test")
    assert not out["ok"] and out["error"] == "NOT_PLANNED" and not cal.created


def test_the_new_quiz_code_does_not_use_the_old_orchestrator():
    """D132: the quiz and booking path (quiz tools, the chat's loop, cards and catalog) never imports the
    orchestrator, and nothing in the chat agent uses the old chat quiz or booking (ASSESS.now / ASSESS.schedule,
    kernel/quiz_topic.py, the old dialogue manager and resolver). The chat's guard and memory reuse orchestrator
    pieces on purpose (D121) and are not part of this path."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[2]
    path = [root / "agent_gateway" / "quiz_tools.py"] + [root / "chat_agent" / f for f in
                                                         ("agent.py", "actions.py", "catalog.py", "gateway.py")]
    imports = [str(f.relative_to(root)) for f in path
               if re.search(r"^\s*(from|import)\s+orchestrator", f.read_text(encoding="utf-8"), re.M)]
    assert not imports, imports
    old = re.compile(r"ASSESS\.(now|schedule)|quiz_topic import|kernel\.quiz_topic|dialogue\.(manager|resolver)|"
                     r"_booked_quiz_topic|_x_assess_")
    files = [root / "agent_gateway" / "quiz_tools.py", *sorted((root / "chat_agent").rglob("*.py")),
             *sorted((root / "chat_agent").rglob("*.md"))]
    used = [str(f.relative_to(root)) for f in files if old.search(f.read_text(encoding="utf-8"))]
    assert not used, used


def test_a_short_quiz_says_how_many_questions_are_ready():
    one = TopicQuizPlanner(Assess(items={"Bernoulli": ["i1"]}), Rec()).start(SID, ["t_bern"], "t_bern")
    assert one["note"] == "Only 1 question is ready on Bernoulli, so this quiz has 1."
    full = TopicQuizPlanner(Assess(items={"Bernoulli": [f"i{n}" for n in range(9)]}), Rec())
    assert "note" not in full.start(SID, ["t_bern"], "t_bern")


# ---------------------------------------------------------------- a repeating quiz: the topic is picked when it runs
class RecWithGoal(Rec):
    def get_skill_progress(self, sid):
        return {"skills": [{"topics": [{"topic_id": "t_nozzle", "completed": False},
                                       {"topic_id": "t_visc", "completed": True},
                                       {"topic_id": "wb_x", "completed": False}]}]}


def test_the_weakest_studied_topic_is_picked_and_goes_through_the_prerequisite_rule():
    class Rec2(Rec):
        def _row(self, tid):
            r = super()._row(tid)
            return {**r, "mastery": {"t_nozzle": 0.6, "t_pipe": 0.2}.get(tid, r["mastery"])}
    pl = TopicQuizPlanner(Assess(), Rec2(mastered={"t_bern", "t_visc"}))
    out = pl.pick(SID, ["t_nozzle", "wb_x", "t_pipe", "t_nozzle"])    # workbook topics are skipped, repeats ignored
    assert out["status"] == "READY" and out["target"]["topic_id"] == "t_pipe" and out["picked_from"] == "studied"
    ask = TopicQuizPlanner(Assess(), Rec()).pick(SID, ["t_pipe"])       # the prerequisite is offered first
    assert ask["status"] == "ASK" and ask["target_if_yes"]["topic_id"] == "t_bern"


def test_nothing_studied_falls_back_to_the_weakest_open_topic_of_the_goal():
    out = TopicQuizPlanner(Assess(), RecWithGoal()).pick(SID, [])
    assert out["picked_from"] == "goal" and out["target"]["topic_id"] == "t_nozzle"
    assert TopicQuizPlanner(Assess(bank={}), RecWithGoal()).pick(SID, [])["status"] == "NO_TOPIC"


def test_series_rule_always_ends():
    from agent_gateway.quiz_tools import series_rule
    assert series_rule("weekly", "2026-12-06T18:00:00+05:30", "2027-01-31", 16) == "FREQ=WEEKLY;UNTIL=20270131"
    assert series_rule("biweekly", "2026-12-06T18:00:00+05:30", None, 4) == "FREQ=WEEKLY;INTERVAL=2;UNTIL=20270103"
    from agent_gateway.registry import ToolError
    with pytest.raises(ToolError):
        series_rule("hourly", "2026-12-06T18:00:00+05:30", None, 4)


def test_book_a_repeating_quiz_names_no_topic_and_the_real_calendar_accepts_it(calendar):
    args = {"student_id": SID, "start": "2026-12-06T18:00:00+05:30", "frequency": "weekly", "dry_run": True}
    out = _registry(Assess(), calendar).execute("calendar.book_test", args, caller="test")
    assert out["ok"], out
    ev = out["result"]["event"]
    assert ev["rrule"].startswith("FREQ=WEEKLY;UNTIL=") and ev["links"] == {"kind": "recurring_quiz"}
    real = _registry(Assess(), calendar).execute("calendar.book_test", {**args, "dry_run": False}, caller="test")
    assert real["ok"] and real["result"]["frequency"] == "weekly"
    assert not _registry(Assess(), calendar).execute("calendar.book_test", {
        "student_id": SID, "start": "2026-12-06T18:00:00+05:30"}, caller="test")["ok"]   # no topic, no frequency


def test_questions_are_written_once_for_the_next_occurrence(calendar):
    a = Assess()
    reg = ToolRegistry(None)
    register_quiz(reg, a, RecWithGoal(), calendar)
    reg.execute("calendar.book_test", {"student_id": SID, "start": "2026-12-06T18:00:00+05:30",
                                       "frequency": "weekly"}, caller="test")
    far = reg.execute("quiz.prepare_recurring", {"student_id": SID, "now": "2026-12-04T09:00:00+05:30"}, caller="test")
    assert far["ok"] and far["result"]["due"] == [] and not a.jobs      # more than a day ahead: nothing yet
    for _ in range(2):                                                  # the day before: written, and only once
        r = reg.execute("quiz.prepare_recurring", {"student_id": SID, "now": "2026-12-05T20:00:00+05:30"},
                        caller="test")
    assert r["ok"] and r["result"]["due"][0]["topic"] == "Nozzles" and len(a.jobs) == 1
# ---------------------------------------------------------------- adding the quiz to the Quizzes tab
class Workbook:
    def __init__(self):
        self.rows: list[dict[str, Any]] = []

    def list_assignments(self, sid, kind=None, status=None, limit=200):
        return {"assignments": self.rows}

    def save_assignment(self, sid, title, kind, assignment_id=None, course_code=None, skill_id=None, due_at=None,
                        quiz_format=None, topic="", actor="student", idem_key=None, now=None):
        if assignment_id is None:
            self.rows.append({"assignment_id": f"asg_{len(self.rows) + 1}", "title": title, "status": "todo",
                              "course_code": course_code, "extra": {"topic": topic}, "actor": actor})
        return {"assignment_id": assignment_id or self.rows[-1]["assignment_id"]}


def test_a_quiz_is_added_to_the_tab_once_and_nothing_is_started():
    a, wb = Assess(items={"Bernoulli": ["i1"]}), Workbook()
    pl = TopicQuizPlanner(a, Rec())
    args = {"student_id": SID, "asked_topic_ids": ["t_pipe"], "topic_id": "t_bern"}
    assert add_to_quizzes(pl, wb, args)["status"] == "ADDED"
    assert add_to_quizzes(pl, wb, args)["status"] == "ALREADY_THERE"
    assert len(wb.rows) == 1 and wb.rows[0]["extra"]["topic"] == "Bernoulli" and wb.rows[0]["actor"] == "agent"
    assert a.sessions == []
    from agent_gateway.registry import ToolError
    with pytest.raises(ToolError, match="not what the plan"):
        add_to_quizzes(pl, wb, {**args, "topic_id": "t_nozzle"})


def test_the_workbook_takes_a_chat_key_with_a_time_zone_offset_unchanged():
    from workbook.service import IDEM
    key = "chat:S1:quiz.add_topic_quiz:2026-12-06T18:00:00+05:30:t_bern"
    assert IDEM.match(key) and not IDEM.match("two words") and not IDEM.match("x" * 201)
