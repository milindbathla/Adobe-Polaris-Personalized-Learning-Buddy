"""Slash commands run by code: no model call, and writes apply at once."""
from __future__ import annotations

from .conftest import SPECS, FakeGateway, obj
from .test_topic_quiz import ASK, BERN, PIPE, QUIZ_SPECS, SES, QuizGateway

S, A, B = {"type": "string"}, {"type": "array"}, {"type": "boolean"}
SID = {"student_id": S}
EXTRA = {
    "recommendation.add_short_goal": {"parameters": obj({**SID, "goal_id": S, "course_code": S, "target_date": S},
                                                        ["student_id", "goal_id", "target_date"]), "mutates": True},
    "quiz.pick_topic": {"parameters": obj({**SID}, ["student_id"]), "mutates": False},
}


class Gw(QuizGateway):
    def __init__(self):
        super().__init__()
        self.handlers["quiz.pick_topic"] = lambda a: {"status": "NO_TOPIC"}
        self.handlers["recommendation.add_short_goal"] = lambda a: {"goal_id": a["goal_id"]}
        self.handlers["recommendation.replan"] = lambda a: {"diff": {"explanations": ["Added 3 blocks."]}}

    def tool_specs(self):
        return {**SPECS, **QUIZ_SPECS, **EXTRA}


def run(make_agent, text, gw=None):
    agent, gw, mb, *_ = make_agent(gw=gw or Gw())
    return agent.handle_turn("S1", SES, text), gw, mb


def test_a_command_never_calls_the_model(make_agent):
    r, gw, mb = run(make_agent, "/help")
    assert "/quiz" in r["text"] and "/exam-prep" in r["text"] and not mb.calls


def test_a_path_or_unknown_word_is_not_a_command(make_agent):
    agent, *_ = make_agent(offline=True)
    assert agent.commands.match("/usr/bin/python") is None and agent.commands.match("hello") is None
    assert agent.commands.match("/quiz pipe") == "quiz" and agent.commands.match("/nope") == "nope"
    assert "no command /nope" in agent.handle_turn("S1", SES, "/nope")["text"]


def test_quiz_asks_the_prerequisite_with_chips_and_a_chip_adds_it(make_agent):
    r, gw, _ = run(make_agent, "/quiz pipe flow")
    assert r["text"] == ASK and gw.called("quiz.add_topic_quiz") == []
    yes = r["cards"][0]["options"][0]["option_id"]
    assert yes == "/quiz id=t_pipe use=t_bern"
    agent, gw2, *_ = make_agent(gw=gw)
    r = agent.handle_turn("S1", SES, yes)
    assert gw.called("quiz.add_topic_quiz")[0]["topic_id"] == "t_bern" and "added" in r["text"]


def test_book_quiz_books_and_replans_with_no_card(make_agent):
    gw = Gw()
    gw.handlers["quiz.plan_topic"] = lambda a: {"status": "READY", "asked_topic_ids": ["t_pipe"], "target": PIPE}
    r, gw, _ = run(make_agent, "/book-quiz 2026-12-11 18:00 pipe flow", gw)
    (b,) = gw.called("calendar.book_test")
    assert b["start"] == "2026-12-11T18:00:00+05:30" and b["topic_id"] == "t_pipe" and r["cards"] == []
    assert gw.called("recommendation.replan")[-1]["event"] == "calendar.changed"


def test_bad_arguments_answer_with_the_usage(make_agent):
    r, gw, _ = run(make_agent, "/book-quiz tomorrow 6pm pipe flow")
    assert "YYYY-MM-DD" in r["text"] and gw.called("calendar.book_test") == []


def test_schedule_runs_the_schedule_step(make_agent):
    r, gw, _ = run(make_agent, "/schedule")
    assert gw.called("recommendation.replan")[0]["event"] == "schedule.requested" and "Added 3 blocks" in r["text"]


def test_block_creates_a_study_block(make_agent):
    r, gw, _ = run(make_agent, "/block 2026-12-08 18:00 60 Thermo")
    ev = gw.called("calendar.user_edit")[0]["payload"]["event_data"]
    assert ev["type"] == "STUDY_BLOCK" and ev["end"] == "2026-12-08T19:00:00+05:30" and ev["title"] == "Thermo"


def test_exam_prep_needs_course_and_date_and_makes_a_short_goal(make_agent):
    r, gw, _ = run(make_agent, "/exam-prep che211")
    assert "Usage" in r["text"] and gw.called("recommendation.add_short_goal") == []
    r, gw, _ = run(make_agent, "/exam-prep che211 2026-12-20")
    assert gw.called("recommendation.add_short_goal")[0] == {
        "student_id": "S1", "goal_id": "exam_prep_CHE211_20261220", "course_code": "CHE211", "target_date": "2026-12-20"}


def test_exam_prep_is_skipped_when_the_exam_is_on_the_calendar(make_agent):
    gw = Gw()
    gw.handlers["calendar.query"] = lambda a: {"events": [{"subtype": "EXAM", "links": {"course_code": "CHE211"}}]}
    r, gw, _ = run(make_agent, "/exam-prep CHE211 2026-12-20", gw)
    assert gw.called("recommendation.add_short_goal") == [] and "already in your plan" in r["text"]


def test_teachback_lists_the_skills_that_need_one(make_agent):
    gw = Gw()
    gw.handlers["assessment.teachback_needs"] = lambda a: {"needs": [{"skill": "sk_dsa", "rule": "T1", "why": "Plateau."}]}
    gw.tool_specs = lambda: {**SPECS, **QUIZ_SPECS, **EXTRA, "assessment.teachback_needs": {
        "parameters": obj({**SID}, ["student_id"]), "mutates": False}}
    r, gw, _ = run(make_agent, "/teachback", gw)
    assert "Plateau." in r["text"] and "Teach-back" in r["text"]


def test_progress_shows_recent_skills_and_each_deadline_with_its_readiness(make_agent):
    gw = Gw()
    gw.handlers["recommendation.get_record"] = lambda a: {
        "goals": ["g_gate_che"], "goal_dates": {"g_gate_che": "2027-02-01"},
        "short_goals": [{"goal_id": "exam_evt_9", "target_date": "2026-12-20", "skills": [{"skill_id": "sk_a", "target_level": 4.0}]}]}
    gw.handlers["recommendation.get_gaps"] = lambda a: {"gaps": [
        {"skill_id": "sk_a", "current": 1.0, "target": 4.0}, {"skill_id": "sk_b", "current": 2.0, "target": 2.0}],
        "excluded_skills": ["sk_x"]}
    gw.handlers["recommendation.catalogue"] = lambda a: {"goals": [{"id": "g_gate_che", "name": "GATE Chemical", "requirements": [
        {"skill_id": "sk_a", "target_level": 4.0}, {"skill_id": "sk_b", "target_level": 2.0},
        {"skill_id": "sk_c", "target_level": 3.0}, {"skill_id": "sk_x", "target_level": 3.0},
        {"skill_id": "sk_o", "target_level": 3.0, "essential": False}]}]}
    gw.handlers["assessment.get_signals"] = lambda a: {"skills": [
        {"skill_name": "Old", "p_mastery": 0.9, "last_practiced_at": "2026-11-01T10:00:00+05:30"},
        {"skill_name": "Fresh", "p_mastery": 0.42, "last_practiced_at": "2026-12-05T10:00:00+05:30"},
        {"skill_name": "Never", "p_mastery": 0.1, "last_practiced_at": ""}]}
    gw.handlers["calendar.query"] = lambda a: {"events": [{"status": "DONE"}, {"status": "SCHEDULED"}, {"status": "CANCELLED"}]}
    gw.handlers["calendar.deadline_horizon"] = lambda a: {"deadlines": [
        {"event_id": "evt_9", "title": "CHE211 end-sem", "start": "2026-12-20T09:00:00+05:30"},
        {"event_id": "7", "title": "CHE211 quiz", "start": "2026-12-09T10:00:00+05:30", "links": {"skill_ids": ["sk_b"]}}]}
    gw.tool_specs = lambda: {**SPECS, **QUIZ_SPECS, **EXTRA, **{n: {"parameters": obj({**SID, "from": S, "horizon_days": {"type": "integer"}, "now": S}, ["student_id"]),
                                                                     "mutates": False} for n in ("calendar.deadline_horizon", "assessment.get_signals")}}
    r, gw, _ = run(make_agent, "/progress", gw)
    t = r["text"]
    assert t.index("Fresh: 42% mastery") < t.index("Old: 90% mastery") and "Never" not in t
    # sk_a 25%, sk_b 100%, sk_c not in the gap list = at target, sk_x excluded, sk_o optional: 75%
    assert "GATE Chemical, 2027-02-01: 75% ready" in t and "exam_evt_9, 2026-12-20: 25% ready" in t
    assert "CHE211 quiz, 2026-12-09: 100% ready" in t and "CHE211 end-sem" not in t   # the exam is its short-term goal
    assert t.index("2026-12-09") < t.index("2026-12-20") < t.index("2027-02-01") and "1 of 2 study blocks" in t


def _knowledge(make_agent, facts, main=None):
    gw = Gw()
    gw.handlers["knowledge.answer"] = lambda a: {"facts": facts, "empty_text": "No lecture covers that."}
    gw.tool_specs = lambda: {**SPECS, **QUIZ_SPECS, **EXTRA, "knowledge.answer": {
        "parameters": obj({**SID, "question": S, "ask_type": S, "explain": B}, ["student_id", "question"]), "mutates": False}}
    agent, gw, mb, *_ = make_agent(main=main, gw=gw)
    return agent.handle_turn("S1", SES, "/ask what is entropy"), gw, mb


def test_ask_answers_from_the_retrieved_lines_with_sources(make_agent):
    from .conftest import says
    r, gw, mb = _knowledge(make_agent, [{"text": "Entropy measures disorder.", "ref": "L3", "source": "lecture", "url": None}],
                           [says("Entropy measures disorder [1].")])
    a = gw.called("knowledge.answer")[0]
    assert a["ask_type"] == "MATERIAL" and a["explain"] and a["question"] == "what is entropy"
    assert "disorder [1]" in r["text"] and "- lecture: L3" in r["text"]
    assert "DATA\n[1] Entropy measures disorder." in mb.calls[0]["messages"][1]["content"]   # the lines go in as data, the question too


def test_ask_says_so_and_calls_no_model_when_nothing_is_found(make_agent):
    r, gw, mb = _knowledge(make_agent, [])
    assert "No lecture covers that." in r["text"] and not mb.calls


def test_ask_lists_notes_by_name_and_a_model_failure_says_try_again(make_agent):
    from .conftest import says
    facts = [{"text": "Your note \"Entropy\": S = k ln W", "ref": "note_77", "type": "NOTE", "source": "your notes", "url": None}]
    r, gw, mb = _knowledge(make_agent, facts, [says("Per your note, S = k ln W [1].")])
    assert "- your notes" in r["text"] and "note_77" not in r["text"]
    gw = Gw()
    gw.handlers["knowledge.answer"] = lambda a: {"facts": facts}
    gw.tool_specs = lambda: {**SPECS, **QUIZ_SPECS, **EXTRA, "knowledge.answer": {
        "parameters": obj({**SID, "question": S, "ask_type": S, "explain": B}, ["student_id", "question"]), "mutates": False}}
    agent, *_ = make_agent(offline=True, gw=gw)   # the offline backend raises when called
    r = agent.handle_turn("S1", SES, "/ask what is entropy")
    assert "Please try again" in r["text"] and "Sources" not in r["text"]
