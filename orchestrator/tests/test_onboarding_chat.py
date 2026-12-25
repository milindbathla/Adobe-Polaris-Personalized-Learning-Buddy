"""Onboarding as a chat (orchestrator/onboarding): one card per turn over the onboarding engine, composer text read
against the open card, the composite academic card, live provisional memory confirmed at the hand-off, and the CLI
rendering. Offline: template buddy lines, a seeded test database."""
from __future__ import annotations

import pytest

from orchestrator.onboarding.cards import CardAnswer
from orchestrator.onboarding.cli import render_turn

from .test_onboarding_handoff import _pg_orchestrator


@pytest.fixture
def chat(tmp_path, clock, seeded_db_url):
    from onboarding.service import OnboardingService
    from onboarding.similarity import build_index
    from onboarding.tests.conftest import INDEX_CFG, write_vectors
    from orchestrator.onboarding.conversation import OnboardingConversation

    write_vectors(seeded_db_url)
    build_index(seeded_db_url, cfg=INDEX_CFG)
    orc = _pg_orchestrator(tmp_path, clock, seeded_db_url)
    svc = OnboardingService(seeded_db_url, clock=orc.clock, on_commit=orc.ingest_onboarding,
                            event_sink=orc.receive_onboarding_event)
    yield OnboardingConversation(svc, orc, orc.llm), orc
    svc.close()


def _until(conv, t, field_id, answers):
    """Answer with ``answers`` (field id -> composer text, default "1" or skip) until ``field_id`` is open."""
    for _ in range(60):
        if t.card is None or t.card.fields[0].field_id == field_id:
            return t
        f = t.card.fields[0]
        t = conv.reply(t.session_id, answers.get(f.field_id) or ("1" if f.options else "s"))
    raise AssertionError(f"{field_id} never came up")


def test_one_card_per_turn_with_numbers_skip_and_a_student_id(chat):
    conv, _ = chat
    t = conv.start()
    assert t.student_id and t.card is not None and len(t.card.fields) == 1
    f = t.card.fields[0]
    assert [o.key for o in f.options][:2] == ["1", "2"]
    out = render_turn(t)
    assert "buddy ▸" in out and "┌" in out and "✕" in out and " 1  " in out
    t2 = conv.reply(t.session_id, "1")                         # a number picks the option
    assert t2.card.fields[0].field_id != f.field_id and t2.lines


def test_typed_text_matches_an_option_and_a_bad_answer_keeps_the_card(chat):
    conv, _ = chat
    t = _until(conv, conv.start(), "programme", {"consent_uploads": "2"})
    t2 = conv.reply(t.session_id, "B.Tech in Chemical Engineering")   # the label, typed
    assert t2.card.fields[0].field_id == "year_of_study"
    t3 = conv.reply(t2.session_id, "9")                                # no option 9
    assert t3.error and t3.card.fields[0].field_id == "year_of_study"


def test_the_academic_card_groups_upload_and_typed_record(chat):
    conv, _ = chat
    t = _until(conv, conv.start(), "gradesheet_upload", {"consent_uploads": "1", "year_of_study": "2"})
    assert t.card.title == "Academic record details"
    assert [f.kind for f in t.card.fields] == ["upload", "textarea"]
    t2 = conv.answer(t.session_id, CardAnswer(card_id=t.card.card_id,
                                              answers={"manual_courses": {"text": "MTH101 A 2025-ODD"}}))
    assert t2.card.fields[0].field_id not in ("gradesheet_upload", "manual_courses")


def test_memory_is_live_and_provisional_then_confirmed_at_the_handoff(chat):
    conv, orc = chat
    t = _until(conv, conv.start(), "interests", {"consent_uploads": "2"})
    t = conv.reply(t.session_id, "1")
    assert t.memory_events and t.memory_events[0].slug.endswith(".md")
    sid = t.student_id
    live = [e for e in orc.persona.all(sid) if e.status == "ACTIVE" and e.provenance.source == "ONBOARDING"]
    assert live and all(e.value.get("provisional") for e in live)
    assert all(e.value.get("onboarding_key") != "starting_report" for e in live)   # summaries wait for the end
    t = _until(conv, t, "review", {"goal_text": "software engineer", "hours_per_week": "3"})
    assert t.done and t.student_id == sid                            # the commit reused the session's student
    final = [e for e in orc.persona.all(sid) if e.status == "ACTIVE" and e.provenance.source == "ONBOARDING"]
    assert final and not any(e.value.get("provisional") for e in final)


def test_dismiss_pauses_and_resumes_on_the_same_card(chat):
    conv, _ = chat
    t = conv.start()
    t2 = conv.reply(t.session_id, "x")
    assert t2.card is None and t2.progress.get("status") == "paused"
    t3 = conv.current(t.session_id)
    assert t3.card is not None and t3.card.fields[0].field_id == t.card.fields[0].field_id


def test_date_ranges_in_a_blackout_answer():
    from datetime import date
    from orchestrator.onboarding.conversation import parse_ranges
    today = date(2027, 7, 26)
    assert parse_ranges("15 to 22 Dec", today) == [(date(2027, 12, 15), date(2027, 12, 22))]
    assert parse_ranges("the week of 3 Jan", today) == [(date(2028, 1, 3), date(2028, 1, 9))]
    assert parse_ranges("end-sems", today) == []


def test_no_basket_questions_and_blocks_wait_until_every_question_is_through(chat):
    from datetime import timedelta
    from pathlib import Path

    from recommendation_system.src.storage import JSONStore
    conv, orc = chat
    # the ChE template KB (slot_schedule: an HSS elective in semester 3), not the seed's placeholder KB. Its elective
    # slots are no longer asked one by one (D192): the course history comes whole at the academic step.
    che = Path(__file__).resolve().parents[2] / "data" / "kb" / "engine" / "che_bt"
    orc.engines.rec.store.write_kb(JSONStore(che).load_kb(), origin="ingest", source_type="institute")
    t = _until(conv, conv.start(), "manual_courses", {"consent_uploads": "2", "year_of_study": "3"})
    t = conv.reply(t.session_id, "CHE201 B 2026-ODD")
    seen, marks = [], []
    for _ in range(60):
        if t.card is None:
            break
        fid = t.card.fields[0].field_id
        seen.append(fid)
        sid = t.student_id
        blocks = [e for e in orc.engines.calendar_events(sid, orc.clock() - timedelta(days=1),
                                                         orc.clock() + timedelta(days=21))
                  if e.get("type") == "STUDY_BLOCK"]
        assert not blocks, f"study blocks written before the last question ({fid})"
        # a goal the seeded test KB can cover (its content has no path for the SDE goal's algorithms skill)
        ans = {"goal_text": "research and a masters in chemical engineering", "hours_per_week": "3",
               "blackouts": "15 to 22 Dec"}.get(fid)
        t = conv.reply(t.session_id, ans or ("1" if t.card.fields[0].options else "s"))
        marks += t.calendar_marks
    assert not any(f.startswith("basket:") for f in seen) and marks
    assert t.done and "review" not in seen                       # the commit came when the questions ran out
    sid = t.progress.get("student_id") or t.student_id
    handoff = next(iter(orc.state.load(sid)["onboarding_handoffs"].values()), {})
    assert orc.engines.current_plan(sid), {k: handoff.get(k) for k in ("plan_built", "plan_version", "plan_error")}
    blocks = [e for e in orc.engines.calendar_events(sid, orc.clock() - timedelta(days=1),
                                                     orc.clock() + timedelta(days=21))
              if e.get("type") == "STUDY_BLOCK"]
    assert blocks
