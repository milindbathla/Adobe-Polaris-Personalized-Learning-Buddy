"""Onboarding end to end on a seeded Postgres: matching in SQL, the question flow (radio / checkbox / Other / None /
Not sure / Skip), uploads with redaction, evidence and readiness, commit into the student record, and no outbound
network call anywhere."""
from __future__ import annotations

import socket
from typing import Any, Callable, Optional

import pytest

from onboarding import assess as A
from onboarding import similarity as SIM
from onboarding.flow import AnswerError
from onboarding.models import NONE, NOT_SURE, OTHER, SKIP, AnswerIn

SHEET = b"""Name: Test Student
Roll No: 230999
Academic Year 2024-25 / I
MTH199Z Mathematics-I   11  A
CHE211  Fluid Mechanics  9  B
ESC101  Computing       14  F
CPI: 8.2
"""
RESUME = b"""Some Person
someone@example.org | +91 98765 43210
Projects
- Built a stock price model in Python with pandas and machine learning
Positions of Responsibility
- Coordinator, Robotics Club: led a team of 12 building line follower robots
Skills
Python, SQL, MATLAB
"""


# ---------------------------------------------------------------- helpers
def first(q) -> str:
    return q.options[0].value


def drive(svc, view, policy: dict[str, Callable[[Any], Optional[AnswerIn]]], limit: int = 80, uploads=None):
    """Answer until done. A policy returns an AnswerIn, or None for the default (first option / skip / a value)."""
    seen = []
    for _ in range(limit):
        if view.done:
            return view, seen
        q = view.question
        seen.append(q.id)
        if q.kind == "upload":
            data = (uploads or {}).get(q.upload_kind)
            if data:
                _, view = svc.upload(view.session_id, q.upload_kind, f"{q.upload_kind}.txt", data)
            else:
                view = svc.answer(view.session_id, AnswerIn(question_id=q.id, selected=[SKIP]))
            continue
        fn = policy.get(q.id) or next((v for k, v in policy.items() if k.endswith("*") and q.id.startswith(k[:-1])),
                                      None)
        a = fn(q) if fn else None
        if a is None and q.id == "excluded_subjects":
            a = AnswerIn(question_id=q.id, selected=[NONE])  # neutral default: a test excludes a subject explicitly
        if a is None:
            if q.kind in ("text",):
                a = AnswerIn(question_id=q.id, selected=[SKIP]) if q.allow_skip else AnswerIn(question_id=q.id,
                                                                                                value="none")
            elif q.kind == "number":
                a = AnswerIn(question_id=q.id, selected=[NOT_SURE]) if q.allow_not_sure else \
                    AnswerIn(question_id=q.id, value=q.min or 0)
            elif q.options:
                a = AnswerIn(question_id=q.id, selected=[first(q)])
            else:
                a = AnswerIn(question_id=q.id, selected=[NONE if q.allow_none else SKIP])
        view = svc.answer(view.session_id, a)
    raise AssertionError(f"flow did not finish: {seen[-10:]}")


def pick(value: str) -> Callable[[Any], AnswerIn]:
    return lambda q: AnswerIn(question_id=q.id, selected=[value])


def other(text: str) -> Callable[[Any], AnswerIn]:
    return lambda q: AnswerIn(question_id=q.id, selected=[OTHER], other_text=text)


# ---------------------------------------------------------------- matching in Postgres
def test_concept_match_and_mentions_run_in_sql(conn):
    hits = SIM.match(conn, "quantitative trading", ["track", "goal", "career"], top_n=5)
    assert hits and "quant" in hits[0]["label"].lower()
    assert hits[0]["via"] and hits[0]["via"][0]["anchor"]
    ment = {m["engine_id"] for m in SIM.mentions(conn, "Built tools in Python and MATLAB", ["skill"])}
    assert {"sk_programming", "sk_numerical"} <= ment          # curated aliases
    assert SIM.match(conn, "and the of", ["career"]) == []      # stopwords anchor nothing


def test_requirement_weights_normalise_and_gates_have_none(svc):
    kb = svc.rec.load_kb()
    cfg = svc.cfg
    m = A.requirement_model(kb, "g_software_sde", cfg)
    assert abs(sum(o["weight"] for o in m["outcomes"]) - 1.0) < 1e-9
    assert m["weight_status"] == "provisional" and m["gates"] == []
    outs = A.assess_outcomes(m, [])
    r = A.readiness(outs, cfg)
    assert r["status"] == "not_yet_assessed" and r["supported_attainment"] is None
    assert r["missing_evidence_upper_bound"] == 1.0
    sel = A.select_diagnostic(outs, cfg)
    assert 0 < len(sel["selected_skill_ids"]) <= cfg["diagnostic"]["skill_limit"]
    assert all(r.startswith("goal-critical") for r in sel["selection_reasons"][:1])


# ---------------------------------------------------------------- full sessions
def _no_network(monkeypatch):
    real = socket.socket.connect

    def guard(self, addr):
        host = addr[0] if isinstance(addr, tuple) else addr
        if host not in ("127.0.0.1", "::1", "localhost") and not str(host).startswith("/"):
            raise AssertionError(f"outbound connection attempted to {addr}")
        return real(self, addr)
    monkeypatch.setattr(socket.socket, "connect", guard)


def test_known_goal_with_uploads_commits_student(svc, conn, monkeypatch):
    _no_network(monkeypatch)
    view = svc.start()
    policy = {
        "consent_uploads": pick("yes"),
        "programme": pick("BTECH_CHE"),
        "year_of_study": pick("2"),
        "activities": lambda q: AnswerIn(question_id=q.id, selected=["tech_club", OTHER],
                                         other_text="quizzing society"),
        "interests": lambda q: AnswerIn(question_id=q.id, selected=["coding", "data"]),
        "goal_mode": pick("know"),
        "goal_text": lambda q: AnswerIn(question_id=q.id, value="software engineer"),
        "hours_per_week": pick("5"),
        "credit_cap": lambda q: AnswerIn(question_id=q.id, value=50),
        "formats": lambda q: AnswerIn(question_id=q.id, selected=["short_videos", "hands_on"]),
        "target_window": pick("one_year"),
        "commitment": pick("committed"),
        "skills_known": lambda q: AnswerIn(question_id=q.id, selected=[q.options[0].value, q.options[1].value]),
        "skill_confidence:*": lambda q: AnswerIn(question_id=q.id, selected=["0.5"]),
        "diagnostic_offer": pick("no"),
        "review": pick("build"),
    }
    view, seen = drive(svc, view, policy, uploads={"gradesheet": SHEET, "resume": RESUME})
    assert view.done and view.progress["status"] == "committed"
    sid = view.progress["student_id"]
    assert sid.startswith("S") and int(sid[1:]) >= 5000
    assert "gradesheet_confirm" in seen and "resume_confirm" in seen and "manual_courses" not in seen
    assert "cpi" not in seen                     # read from the gradesheet

    s = conn.execute("SELECT * FROM student.student WHERE student_id = %s", (sid,)).fetchone()
    assert s["programme_id"] == "BTECH_CHE" and s["current_year"] == 2 and s["cpi"] == 8.2 and s["synthetic"]
    recs = {(r["status"], r["code"]) for r in conn.execute(
        "SELECT status, code FROM student.course_record WHERE student_id = %s", (sid,))}
    # MTH199Z is in no catalogue under either spelling, so it is kept as written and reported as a pending reference
    # instead of being renamed (BASE-01). It used to be MTH101, which the local course-skill rubric workbook (xls/,
    # git-ignored) adds as the catalogue stub MTH101A: the test then depended on which files a machine had.
    assert ("completed", "MTH199Z") in recs and ("backlog", "ESC101") in recs
    goals = conn.execute("SELECT doc FROM student.engine_doc WHERE student_id = %s AND part = 'goals'",
                         (sid,)).fetchone()["doc"]
    assert goals["active_goals"][0]["profile_ref"] and goals["active_goals"][0]["stream"] == "GOAL_PRIMARY"
    assert any(p["stream"] == "BACKLOG" for p in goals["priority_stack"])
    prefs = conn.execute("SELECT doc FROM student.engine_doc WHERE student_id = %s AND part = 'preferences'",
                         (sid,)).fetchone()["doc"]
    assert prefs["hours_per_week"] == 5 and prefs["format_weights"]["VIDEO"] == 1.0
    assert prefs["max_item_minutes"] == 20
    mastery = conn.execute("SELECT doc FROM student.engine_doc WHERE student_id = %s AND part = 'mastery'",
                           (sid,)).fetchone()["doc"]
    # a self-confidence of 0.5 is a small pooled prior, not a score of 50
    assert mastery["skills"] and all(0.3 < v["p_mastery"] < 0.5 for v in mastery["skills"].values())

    # nothing personal was stored anywhere
    dump = str(conn.execute("SELECT extraction FROM onboarding.upload").fetchall()) + \
        str(conn.execute("SELECT state FROM onboarding.session WHERE session_id = %s", (view.session_id,)).fetchone())
    for pii in ("Test Student", "230999", "someone@example.org", "98765", "Some Person"):
        assert pii not in dump

    # evidence, events and audit
    claims = conn.execute("SELECT source_kind, label, score, self_confidence FROM onboarding.evidence_claim "
                          "WHERE session_id = %s AND invalid_at IS NULL", (view.session_id,)).fetchall()
    kinds = {c["source_kind"] for c in claims}
    assert "self_report" in kinds and kinds & {"resume_skill", "resume_project", "por"}
    assert all(c["score"] is None for c in claims if c["label"] == "self_declared")
    topics = {r["topic"] for r in conn.execute("SELECT topic FROM onboarding.event WHERE session_id = %s",
                                               (view.session_id,))}
    assert topics == {"profile.changed", "goal.changed", "preferences.changed", "evidence.recorded",
                      "onboarding.completed"}
    rep = svc.report(view.session_id)
    assert rep["schema_version"] == "assess.v1" and rep["goal"]["catalogue_id"]
    r = rep["readiness"]
    assert r["missing_evidence_upper_bound"] >= (r["supported_attainment"] or 0)
    assert rep["diagnostic"]["status"] == "skipped"
    assert any("MTH199Z" in x for x in rep["assumptions_and_conflicts"])   # kept, flagged as not in the catalogue


def test_dont_know_path_suggests_professions_and_goals(svc, conn, monkeypatch):
    _no_network(monkeypatch)
    view = svc.start()
    asked: dict[str, Any] = {}

    def keep(qid, fn):
        def f(q):
            asked[qid] = q
            return fn(q)
        return f
    policy = {
        "consent_uploads": pick("no"),
        "programme": pick("BTECH_CHE"),
        "manual_courses": lambda q: AnswerIn(question_id=q.id, value="MTH101 A 2025-ODD\nCHE211"),
        "cpi": lambda q: AnswerIn(question_id=q.id, selected=[NOT_SURE]),
        "interests": lambda q: AnswerIn(question_id=q.id, selected=["markets", "puzzles_math"]),
        "goal_mode": pick("dont_know"),
        "dk_skills": keep("dk_skills", lambda q: AnswerIn(question_id=q.id, selected=[q.options[0].value])),
        # with no career workbook ingested (kb.career empty) there are no professions to pick: type one instead
        "professions": keep("professions", lambda q: AnswerIn(question_id=q.id, selected=[q.options[0].value])
                            if q.options else AnswerIn(question_id=q.id, selected=[OTHER],
                                                       other_text="quantitative trader")),
        "goal_choice": keep("goal_choice", lambda q: AnswerIn(question_id=q.id, selected=[q.options[0].value])),
        "review": pick("build"),
    }
    view, seen = drive(svc, view, policy)
    assert view.done
    assert "gradesheet_upload" not in seen and "resume_upload" not in seen   # no consent, no uploads
    careers = conn.execute("SELECT count(*) AS n FROM kb.career WHERE invalid_at IS NULL").fetchone()["n"]
    if careers:
        assert asked["professions"].options, "professions come from the student's interests"
    else:   # BASE-02: without career rows the flow still finishes and still suggests goals
        assert asked["professions"].allow_other
    gq = asked["goal_choice"]
    assert gq.options[-1].value == "explore"
    top = gq.options[0]
    assert "advantages" in top.detail and "disadvantages" in top.detail and top.detail["note"]
    rep = svc.report(view.session_id)
    assert "CPI" in rep["missing_inputs"]
    assert rep["academic_ledger"][1]["status"] == "current"   # no grade on a manual row -> taking it now


def test_validation_other_and_edit(svc, conn):
    view = svc.start()
    sid = view.session_id
    with pytest.raises(AnswerError):
        svc.answer(sid, AnswerIn(question_id="consent_uploads", selected=["maybe"]))
    with pytest.raises(AnswerError):
        svc.answer(sid, AnswerIn(question_id="programme", selected=["BTECH_CHE"]))   # not the current screen
    view = svc.answer(sid, AnswerIn(question_id="consent_uploads", selected=["no"]))
    with pytest.raises(AnswerError):   # Other needs its text
        svc.answer(sid, AnswerIn(question_id="programme", selected=[OTHER]))
    view = svc.answer(sid, AnswerIn(question_id="programme", selected=[OTHER],
                                    other_text="B.Tech in Chemical Engg"))
    assert view.question.id == "programme_confirm"                # a trigram match is a suggestion, not an answer
    view = svc.answer(sid, AnswerIn(question_id="programme_confirm", selected=["yes"]))
    st = conn.execute("SELECT state FROM onboarding.session WHERE session_id = %s", (sid,)).fetchone()["state"]
    assert st["profile"]["programme_id"] == "BTECH_CHE"          # confirmed by the student, text kept
    row = conn.execute("SELECT other_text, resolved FROM onboarding.answer WHERE session_id = %s AND "
                       "question_id = 'programme' AND invalid_at IS NULL", (sid,)).fetchone()
    assert row["other_text"] == "B.Tech in Chemical Engg" and row["resolved"]["match"]["id"] == "BTECH_CHE"

    # idempotent answer
    v1 = svc.answer(sid, AnswerIn(question_id="year_of_study", selected=["3"], idempotency_key="k-year"))
    v2 = svc.answer(sid, AnswerIn(question_id=v1.question.id, selected=[v1.question.options[0].value],
                                  idempotency_key="k-year"))
    assert v2.notice == "already recorded"

    # multi-select limits and None exclusivity
    while view.question is None or view.question.id != "interests":
        q = svc.current(sid).question
        if q.id == "interests":
            break
        if q.kind == "text":
            svc.answer(sid, AnswerIn(question_id=q.id, selected=[SKIP]))
        elif q.kind == "number":
            svc.answer(sid, AnswerIn(question_id=q.id, selected=[NOT_SURE]))
        else:
            svc.answer(sid, AnswerIn(question_id=q.id, selected=[q.options[0].value]))
        view = svc.current(sid)
    with pytest.raises(AnswerError):
        svc.answer(sid, AnswerIn(question_id="interests", selected=["coding", "data", "markets", "writing"]))
    with pytest.raises(AnswerError):
        svc.answer(sid, AnswerIn(question_id="interests", selected=["coding", NONE]))

    # edit: going back re-asks the question, the old answer is kept in history
    view = svc.edit(sid, "year_of_study")
    assert view.question.id == "year_of_study"
    n = conn.execute("SELECT count(*) AS n FROM onboarding.answer WHERE session_id = %s AND question_id = "
                     "'year_of_study'", (sid,)).fetchone()["n"]
    assert n == 1 and conn.execute("SELECT count(*) AS n FROM onboarding.answer WHERE session_id = %s AND "
                                   "question_id = 'year_of_study' AND invalid_at IS NULL",
                                   (sid,)).fetchone()["n"] == 0


def test_unresolved_goal_goes_to_category_questions(svc, monkeypatch):
    _no_network(monkeypatch)
    view = svc.start()
    policy = {
        "consent_uploads": pick("no"),
        "programme": pick("BTECH_CHE"),
        "goal_mode": pick("know"),
        "goal_text": lambda q: AnswerIn(question_id=q.id, value="zzqx blorf"),   # matches nothing
        "goal_category": pick("job"),
        "review": pick("build"),
    }
    view, seen = drive(svc, view, policy)
    assert "goal_category" in seen and "job_role" in seen and "job_company_type" in seen
    assert "goal_confirm" not in seen
    assert view.done


def test_upload_without_consent_is_refused(svc):
    from onboarding.service import OnboardingError
    view = svc.start()
    svc.answer(view.session_id, AnswerIn(question_id="consent_uploads", selected=["no"]))
    with pytest.raises(OnboardingError):
        svc.upload(view.session_id, "gradesheet", "g.txt", SHEET)
