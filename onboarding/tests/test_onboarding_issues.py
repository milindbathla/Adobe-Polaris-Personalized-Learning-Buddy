"""Regressions for the onboarding issue register (ONB-01 to ONB-09): corrections need text and a second look,
a similar programme name is only a suggestion, a bare "yes" names no weeks, the review shows the report and
"change" does not end the flow, an unavailable diagnostic is said out loud, and the terminal's input parsing."""
from __future__ import annotations

import pytest

from onboarding.__main__ import _print_block, parse_choice
from onboarding.flow import AnswerError
from onboarding.models import NONE, NOT_SURE, OTHER, SKIP, AnswerIn, Option, Question

from .test_onboarding_db import RESUME, SHEET, first, pick


def state(conn, sid):
    return conn.execute("SELECT state FROM onboarding.session WHERE session_id = %s", (sid,)).fetchone()["state"]


def drive_to(svc, view, stop: str, policy: dict, uploads=None, limit: int = 60):
    """Answer with defaults (first option / skip / not sure) until question ``stop`` is on screen."""
    for _ in range(limit):
        if view.done:
            raise AssertionError(f"finished before {stop}")
        q = view.question
        if q.id == stop:
            return view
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
        if a is None:
            if q.kind == "text":
                a = AnswerIn(question_id=q.id, selected=[SKIP] if q.allow_skip else [], value=None if q.allow_skip
                             else "none")
            elif q.kind == "number":
                a = AnswerIn(question_id=q.id, selected=[NOT_SURE]) if q.allow_not_sure else \
                    AnswerIn(question_id=q.id, value=q.min or 0)
            elif q.options:
                a = AnswerIn(question_id=q.id, selected=[first(q)])
            else:
                a = AnswerIn(question_id=q.id, selected=[NONE if q.allow_none else SKIP])
        view = svc.answer(view.session_id, a)
    raise AssertionError(f"{stop} never asked")


POLICY = {"consent_uploads": pick("yes"), "programme": pick("BTECH_CHE"), "year_of_study": pick("2"),
          "goal_mode": pick("know"), "goal_text": lambda q: AnswerIn(question_id=q.id, value="software engineer"),
          "skill_confidence:*": lambda q: AnswerIn(question_id=q.id, selected=["0.5"])}
NO_UPLOADS = {**POLICY, "consent_uploads": pick("no")}


# ---------------------------------------------------------------- ONB-02 corrections
def test_gradesheet_correction_needs_text_and_reconfirmation(svc, conn):
    view = drive_to(svc, svc.start(), "gradesheet_confirm", POLICY, uploads={"gradesheet": SHEET})
    sid = view.session_id
    with pytest.raises(AnswerError):   # "Some rows are wrong" with nothing typed
        svc.answer(sid, AnswerIn(question_id="gradesheet_confirm", selected=["fix"]))
    with pytest.raises(AnswerError):   # text that holds no course row
        svc.answer(sid, AnswerIn(question_id="gradesheet_confirm", selected=["fix"], other_text="it is all wrong"))
    view = svc.answer(sid, AnswerIn(question_id="gradesheet_confirm", selected=["fix"],
                                    other_text="ESC101 C 2024-ODD"))
    assert view.question.id == "gradesheet_confirm" and "correction" in (view.notice or "")
    rows = {r["code"]: r for r in view.question.context["extraction"]["courses"]}
    assert rows["ESC101"]["grade"] == "C" and rows["ESC101"].get("typed")
    assert state(conn, sid)["ledger"]["confirmed"] is False       # a rejected sheet is not confirmed

    view = svc.answer(sid, AnswerIn(question_id="gradesheet_confirm", selected=["fix"],
                                    other_text="CHE211 A 2024-ODD"))
    rows = {r["code"]: r for r in view.question.context["extraction"]["courses"]}
    assert rows["ESC101"]["grade"] == "C" and rows["CHE211"]["grade"] == "A"   # the first round is kept

    view = svc.answer(sid, AnswerIn(question_id="gradesheet_confirm", selected=["confirm"]))
    assert view.question.id != "gradesheet_confirm"
    led = state(conn, sid)["ledger"]
    by_code = {r["code"]: r for r in led["courses"]}
    assert led["confirmed"] is True and by_code["ESC101"]["grade"] == "C" and by_code["CHE211"]["grade"] == "A"


def test_gradesheet_row_read_wrongly_can_be_removed(svc, conn):
    view = drive_to(svc, svc.start(), "gradesheet_confirm", POLICY, uploads={"gradesheet": SHEET})
    sid = view.session_id
    assert "MTH199Z" in state(conn, sid)["ledger"]["pending_references"]
    svc.answer(sid, AnswerIn(question_id="gradesheet_confirm", selected=["confirm"],
                             other_text="REMOVE MTH199Z 2024-ODD\nESC101 2024-ODD 14 C"))
    led = state(conn, sid)["ledger"]
    by_code = {r["code"]: r for r in led["courses"]}
    assert set(by_code) == {"CHE211", "ESC101"} and by_code["ESC101"]["grade"] == "C"
    assert led["confirmed"] is True and "MTH199Z" not in led["pending_references"]


def test_gradesheet_removal_alone_is_shown_before_confirming(svc, conn):
    view = drive_to(svc, svc.start(), "gradesheet_confirm", POLICY, uploads={"gradesheet": SHEET})
    sid = view.session_id
    view = svc.answer(sid, AnswerIn(question_id="gradesheet_confirm", selected=["fix"],
                                    other_text="remove CHE211"))
    assert view.question.id == "gradesheet_confirm"
    shown = {r["code"] for r in view.question.context["extraction"]["courses"]}
    assert shown == {"MTH199Z", "ESC101"}
    assert {r["code"] for r in state(conn, sid)["ledger"]["courses"]} == shown   # no row made from the word REMOVE


def test_resume_correction_is_shown_again_before_confirming(svc, conn):
    view = drive_to(svc, svc.start(), "resume_confirm", POLICY, uploads={"gradesheet": SHEET, "resume": RESUME})
    sid = view.session_id
    with pytest.raises(AnswerError):
        svc.answer(sid, AnswerIn(question_id="resume_confirm", selected=["fix"]))
    view = svc.answer(sid, AnswerIn(question_id="resume_confirm", selected=["fix"],
                                    other_text="Projects\n- Built a REST API in Go"))
    assert view.question.id == "resume_confirm"
    assert any("REST API" in i["text"] for i in view.question.context["extraction"]["items"])
    assert state(conn, sid)["extraction"]["resume"]["confirmed"] is False
    view = svc.answer(sid, AnswerIn(question_id="resume_confirm", selected=["confirm"]))
    assert view.question.id != "resume_confirm"
    res = state(conn, sid)["extraction"]["resume"]
    assert res["confirmed"] is True and any(i.get("typed") and "REST API" in i["text"] for i in res["items"])


# ---------------------------------------------------------------- ONB-08 programme
def test_unlisted_programme_is_not_assigned_by_similarity(svc, conn):
    view = svc.start()
    sid = view.session_id
    svc.answer(sid, AnswerIn(question_id="consent_uploads", selected=["no"]))
    view = svc.answer(sid, AnswerIn(question_id="programme", selected=[OTHER],
                                    other_text="B.Tech in Mechanical Engineering"))
    if view.question.id == "programme_confirm":   # close enough to suggest; still the student's call
        assert "Mechanical" in view.question.prompt
        view = svc.answer(sid, AnswerIn(question_id="programme_confirm", selected=["no"]))
    prof = state(conn, sid)["profile"]
    assert "programme_id" not in prof and prof["programme_custom"] == "B.Tech in Mechanical Engineering"
    assert any("programme" in m for m in state(conn, sid)["missing_inputs"])


def test_unlisted_programme_blocks_the_plan_instead_of_using_another(svc, conn):
    policy = {**NO_UPLOADS, "programme": lambda q: AnswerIn(question_id=q.id, selected=[OTHER],
                                                             other_text="B.Tech in Mechanical Engineering"),
              "programme_confirm": pick("no"), "diagnostic_offer": pick("no")}
    view = drive_to(svc, svc.start(), "review", policy)
    view = svc.answer(view.session_id, AnswerIn(question_id="review", selected=["build"]))
    assert not view.done and "programme" in (view.notice or "")
    assert conn.execute("SELECT count(*) AS n FROM onboarding.session WHERE session_id = %s AND status = "
                        "'committed'", (view.session_id,)).fetchone()["n"] == 0


# ---------------------------------------------------------------- ONB-07 blackouts
def test_blackouts_bare_yes_asks_for_the_weeks(svc):
    view = drive_to(svc, svc.start(), "blackouts", NO_UPLOADS)
    sid = view.session_id
    for bare in ("yes", "Yes.", "ok"):
        with pytest.raises(AnswerError):
            svc.answer(sid, AnswerIn(question_id="blackouts", value=bare))
    view = svc.answer(sid, AnswerIn(question_id="blackouts", value="Nov 20-30 end-semester exams"))
    assert view.question.id != "blackouts"


def test_blackouts_none_still_works(svc):
    view = drive_to(svc, svc.start(), "blackouts", NO_UPLOADS)
    view = svc.answer(view.session_id, AnswerIn(question_id="blackouts", selected=[NONE]))
    assert view.question.id != "blackouts"


# ---------------------------------------------------------------- ONB-04 / ONB-05 review
def test_review_shows_report_and_change_does_not_end_the_flow(svc, conn):
    policy = {**NO_UPLOADS, "diagnostic_offer": pick("no")}
    view = drive_to(svc, svc.start(), "review", policy)
    sid = view.session_id
    rep = view.question.context["report"]
    assert rep["status"] == "preview" and rep["schema_version"] == "assess.v1"
    assert rep["goal"]["resolved_name"] and "readiness" in rep and "academic_ledger" in rep

    view = svc.answer(sid, AnswerIn(question_id="review", selected=["change"]))
    assert not view.done and view.question.id == "review" and "edit" in (view.notice or "")
    editable = {r["question_id"] for r in view.question.context["editable"]}
    assert "hours_per_week" in editable and "review" not in editable
    assert {r["question_id"] for r in svc.answered(sid)} == editable

    view = svc.edit(sid, "hours_per_week")
    assert view.question.id == "hours_per_week"
    view = svc.answer(sid, AnswerIn(question_id="hours_per_week", selected=[view.question.options[-1].value]))
    view = drive_to(svc, view, "review", policy)            # a fresh review, with a fresh preview
    assert view.question.context["report"]["status"] == "preview"
    assert conn.execute("SELECT count(*) AS n FROM onboarding.session WHERE session_id = %s AND status = "
                        "'committed'", (sid,)).fetchone()["n"] == 0
    view = svc.answer(sid, AnswerIn(question_id="review", selected=["build"]))
    assert view.done and view.progress["status"] == "committed"


def test_preview_matches_the_committed_report(svc):
    view = drive_to(svc, svc.start(), "review", {**NO_UPLOADS, "diagnostic_offer": pick("no")})
    preview = view.question.context["report"]
    view = svc.answer(view.session_id, AnswerIn(question_id="review", selected=["build"]))
    stored = svc.latest_report(view.progress["student_id"])
    for key in ("goal", "academic_ledger", "constraints_and_preferences", "outcome_assessments", "readiness",
                "diagnostic", "missing_inputs"):
        assert preview[key] == stored[key], key


# ---------------------------------------------------------------- ONB-03 diagnostic
def test_unavailable_diagnostic_is_said_out_loud(svc, conn):
    view = drive_to(svc, svc.start(), "diagnostic_offer", NO_UPLOADS)
    yes = next(o for o in view.question.options if o.value == "yes")
    if yes.detail.get("bank_items"):
        pytest.skip("the seeded bank has items for these skills; the unavailable path is not reachable here")
    assert "can't run now" in yes.detail["note"] and "scheduled" not in yes.detail["note"]
    view = svc.answer(view.session_id, AnswerIn(question_id="diagnostic_offer", selected=["yes"]))
    assert "could not run" in (view.notice or "")
    assert state(conn, view.session_id)["diagnostic"]["status"] == "unavailable"


# ---------------------------------------------------------------- ONB-09 secondary goal
def test_secondary_goal_is_kept_and_its_scope_stated(svc, conn):
    policy = {**NO_UPLOADS, "goal_secondary": lambda q: AnswerIn(question_id=q.id, selected=[q.options[0].value])
              if q.options else AnswerIn(question_id=q.id, selected=[NONE]), "diagnostic_offer": pick("no")}
    view = drive_to(svc, svc.start(), "skills_known", policy)
    sec = (state(conn, view.session_id)["goal"] or {}).get("secondary")
    if not sec:
        pytest.skip("no second goal was offered for this profile")
    assert "main goal" in view.question.prompt and sec["name"] in view.question.context["note"]
    view = drive_to(svc, view, "review", policy)
    rep = view.question.context["report"]
    assert rep["goal"]["secondary"]["name"] == sec["name"]
    assert any("Only the main goal was assessed" in x for x in rep["limitations"])


# ---------------------------------------------------------------- ONB-01 / ONB-06 / ONB-13 terminal input
def _q(kind="multi", n=4, **kw):
    return Question(id="x", step="s", kind=kind, prompt="p",
                    options=[Option(value=f"v{i}", label=f"L{i}") for i in range(1, n + 1)], **kw)


@pytest.mark.parametrize("raw", ["1,3", "1, 3", "1 3", " 1 ,  3 "])
def test_multi_select_accepts_commas_and_spaces(raw):
    a, _ = parse_choice(_q(), raw)
    assert a.selected == ["v1", "v3"]


def test_ranked_order_is_kept():
    a, _ = parse_choice(_q(ranked=True), "3 1 2")
    assert a.selected == ["v3", "v1", "v2"]


@pytest.mark.parametrize("raw", ["1,999", "1,abc", "0", "1 x", "", "n"])
def test_any_bad_token_rejects_the_whole_answer(raw):
    with pytest.raises(AnswerError):
        parse_choice(_q(), raw)          # "n" too: this question has no None


def test_single_select_refuses_several():
    with pytest.raises(AnswerError):
        parse_choice(_q(kind="single"), "1 2")


def test_other_text_keeps_spaces_and_specials_map():
    a, ask = parse_choice(_q(allow_other=True), "2 o: quizzing society, debating")
    assert a.selected == ["v2", OTHER] and a.other_text == "quizzing society, debating" and not ask
    a, ask = parse_choice(_q(allow_other=True), "o")
    assert a.selected == [OTHER] and ask
    a, _ = parse_choice(_q(allow_none=True), "n")
    assert a.selected == [NONE]
    with pytest.raises(AnswerError):
        parse_choice(_q(), "o: something")   # no Other on this question


def test_extraction_preview_is_never_cut(capsys):
    ext = {"courses": [{"code": f"C{i:03d}", "title": "x" * 40} for i in range(200)], "future_field": {"a": 1}}
    _print_block("what I read", ext)
    out = capsys.readouterr().out
    assert "C000" in out and "C199" in out and "future_field" in out


# ---------------------------------------------------------------- to-do board, 2026-12-02
def test_rough_idea_role_pick_is_the_goal(svc, conn):
    """'I have a rough idea' -> a job -> a role: the role is a goal, so it is accepted there and the later goal
    suggestions start from it (the screen then need not ask for the goal again)."""
    policy = {**NO_UPLOADS, "goal_mode": pick("rough"), "goal_category": pick("job")}
    view = drive_to(svc, svc.start(), "job_role", policy)
    role = view.question.options[0]
    view = svc.answer(view.session_id, AnswerIn(question_id="job_role", selected=[role.value]))
    acc = state(conn, view.session_id)["goal"].get("accepted") or {}
    assert acc.get("concept_ref") == role.value
    view = drive_to(svc, view, "goal_choice", policy)
    assert view.question.options[0].value == role.value


def test_other_departments_core_goals_are_not_suggested():
    """A chemical engineering student is not offered 'EE Core' or 'ME Core'; an EE student keeps 'EE Core'.
    (The test KB's word vectors never rank these goals, so the rule every goal list goes through is checked.)"""
    from types import SimpleNamespace
    from onboarding.questions import fits_programme
    che = SimpleNamespace(state={"profile": {"programme_id": "BTECH_CHE"}})
    ee = SimpleNamespace(state={"profile": {"programme_id": "BTECH_EE"}})
    assert not fits_programme(che, {"name": "EE Core"}) and not fits_programme(che, {"name": "ME Core"})
    assert not fits_programme(che, {"name": "Aerospace Core"})
    assert fits_programme(ee, {"name": "EE Core"}) and not fits_programme(ee, {"name": "ME Core"})
    assert fits_programme(che, {"name": "Software Engineer (SDE)"})


def test_multi_pick_questions_take_at_most_two(svc, conn):
    """Only learning formats and excluded subjects take more than two picks."""
    from onboarding import config as C
    multi = {q["id"]: q.get("max_select") for q in C.flow()["questions"] if q["kind"] == "multi"}
    wide = {"formats", "excluded_subjects"}
    assert all(n == 2 for qid, n in multi.items() if qid not in wide), multi
    view = drive_to(svc, svc.start(), "interests", NO_UPLOADS)
    with pytest.raises(AnswerError):
        svc.answer(view.session_id, AnswerIn(question_id="interests", selected=[o.value for o in view.question.options[:3]]))


def test_diagnostic_shows_at_most_the_limit_even_when_every_question_is_skipped():
    """Skips count towards question_limit: the student never sees more than the cap (to-do board 2026-12-02)."""
    from types import SimpleNamespace
    from onboarding import flow as fl
    items = [{"item_id": f"i{n}", "skill_primary": "sk_a", "bloom_level": 3} for n in range(30)]
    state = {"diagnostic": {"status": "running", "attempts": [], "skipped_items": [],
                            "selected_skill_ids": ["sk_a"]}}
    ctx = SimpleNamespace(state=state, cfg={"diagnostic": {"question_limit": 10}},
                          cache={"diag_plan": {}, "diag_items": items})
    shown = []
    while (nxt := fl.next_diag_item(ctx)) is not None:
        shown.append(nxt)
        state["diagnostic"]["skipped_items"].append(nxt)
        assert len(shown) <= 30
    assert len(shown) == 10


def test_strongest_skills_does_not_mention_a_resume_that_was_not_uploaded(svc, conn):
    """With no resume, nothing is pre-selected from one, so the question does not say so (to-do board 2026-12-02)."""
    view = drive_to(svc, svc.start(), "dk_skills", {**NO_UPLOADS, "goal_mode": pick("dont_know")})
    assert "resume" not in view.question.prompt.lower()


def test_a_removal_also_drops_the_row_typed_for_that_course_before(svc, conn):
    view = drive_to(svc, svc.start(), "gradesheet_confirm", POLICY, uploads={"gradesheet": SHEET})
    sid = view.session_id
    svc.answer(sid, AnswerIn(question_id="gradesheet_confirm", selected=["fix"], other_text="ESC101 C 2024-ODD"))
    svc.answer(sid, AnswerIn(question_id="gradesheet_confirm", selected=["fix"], other_text="remove ESC101"))
    svc.answer(sid, AnswerIn(question_id="gradesheet_confirm", selected=["confirm"]))
    assert "ESC101" not in {r["code"] for r in state(conn, sid)["ledger"]["courses"]}


def test_a_repeated_send_of_an_answered_question_shows_the_next_one(svc):
    """S5009 (2026-12-10): the activities answer was saved, the screen had not caught up and sent it again, and saw
    "this screen asks interests, not activities" with activities asked once more. A repeat is not an error now."""
    view = drive_to(svc, svc.start(), "activities", NO_UPLOADS)
    sid = view.session_id
    a = AnswerIn(question_id="activities", selected=[first(view.question)])
    after = svc.answer(sid, a)
    assert after.question.id != "activities"
    again = svc.answer(sid, a)
    assert again.question.id == after.question.id and not again.notice
    # a question never asked is still refused
    with pytest.raises(AnswerError):
        svc.answer(sid, AnswerIn(question_id="review", selected=["build"]))
