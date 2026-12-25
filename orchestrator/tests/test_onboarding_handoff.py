"""Onboarding -> Personalize (D39): a committed assess.v1 report reaches the orchestrator, which writes the confirmed
answers to persona memory (ACTIVE, provenance ONBOARDING), records what is unknown, queues only cards an answer can
act on, and builds the first plan. Idempotent per report version; a failed handoff is retried by the sweep."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from onboarding.models import NOT_SURE, AnswerIn

from .conftest import word_vectors

ROOT = Path(__file__).resolve().parents[2]


def _pg_orchestrator(tmp_path: Path, clock, url: str):
    """The offline harness, but the recommender reads the same Postgres onboarding writes the student to."""
    from agent_gateway.app import build_registry
    from agent_gateway.calendar_tools import CalendarBundle
    from assessment_agent.config import LLMSettings
    from assessment_agent.service import AssessmentService
    from assessment_agent.store import AssessmentStore
    from orchestrator.kernel.orchestrator import Orchestrator
    from orchestrator.llm.client import NullBackend, StructuredLLM
    from recommendation_system.src.pg_store import PgStore
    from recommendation_system.src.service import RecommendationService

    cal_dir = tmp_path / "cal"
    shutil.copytree(ROOT / "calander object" / "data", cal_dir)
    rec = RecommendationService(store=PgStore(url))
    cal = CalendarBundle(str(cal_dir))
    offline = LLMSettings(model=None, models=[], api_key=None, api_keys=[])
    reg = build_registry(AssessmentService(store=AssessmentStore(url), settings=offline), rec, None, cal)
    return Orchestrator(reg, rec, data_dir=str(tmp_path / "orch"), llm=StructuredLLM(NullBackend()), clock=clock,
                        async_agent=False, memory_embed=word_vectors)


@pytest.fixture
def onboarded(tmp_path, clock, seeded_db_url):
    """A student onboarded end to end with the orchestrator's handoff as the commit hook."""
    from onboarding.service import OnboardingService
    from onboarding.similarity import build_index
    from onboarding.tests.conftest import INDEX_CFG, write_vectors
    from onboarding.tests.test_onboarding_db import RESUME, SHEET, drive, pick

    write_vectors(seeded_db_url)
    build_index(seeded_db_url, cfg=INDEX_CFG)
    orc = _pg_orchestrator(tmp_path, clock, seeded_db_url)
    svc = OnboardingService(seeded_db_url, clock=orc.clock, on_commit=orc.ingest_onboarding,
                            event_sink=orc.receive_onboarding_event)
    policy = {
        "consent_uploads": pick("yes"), "programme": pick("BTECH_CHE"), "year_of_study": pick("2"),
        "interests": lambda q: AnswerIn(question_id=q.id, selected=["coding", "data"]),
        "goal_mode": pick("know"),
        "goal_text": lambda q: AnswerIn(question_id=q.id, value="software engineer"),
        "hours_per_week": pick("5"),
        "credit_cap": lambda q: AnswerIn(question_id=q.id, selected=[NOT_SURE]),
        "formats": lambda q: AnswerIn(question_id=q.id, selected=["worked_examples", "short_videos"]),
        "target_window": pick("one_year"), "commitment": pick("committed"),
        "skills_known": lambda q: AnswerIn(question_id=q.id, selected=[q.options[0].value]),
        "skill_confidence:*": lambda q: AnswerIn(question_id=q.id, selected=["0.5"]),
        "diagnostic_offer": pick("later"),
        "review": pick("build"),
    }
    view, _ = drive(svc, svc.start(), policy, uploads={"gradesheet": SHEET, "resume": RESUME})
    yield orc, svc, view
    svc.close()


def test_report_is_handed_to_personalize(onboarded):
    orc, svc, view = onboarded
    assert view.done and view.progress["handoff"] == "handed_off"
    sid = view.progress["student_id"]

    rep = svc.latest_report(sid)
    assert rep["schema_version"] == "assess.v1" and rep["assessment_version"] == 1
    assert rep["handoff"]["handed_off_at"] and rep["handoff"]["entries_written"]

    ents = [e for e in orc.persona.all(sid) if e.provenance.source == "ONBOARDING"]
    assert ents and all(e.status == "ACTIVE" for e in ents)
    assert all(e.provenance.evidence_ids == [f"{rep['assessment_id']}#v1"] for e in ents)
    by_key = {e.value["onboarding_key"]: e for e in ents}
    goal = by_key["goal.primary"]
    assert goal.kind == "INTENT" and goal.modality == "COMMITTED" and goal.subject_refs[0].startswith("goal:")
    assert by_key["hours_per_week"].kind == "CONSTRAINT" and by_key["hours_per_week"].value["value"] == 5
    assert by_key["formats"].value["value"] == ["worked_examples", "short_videos"]
    assert "missing.preferred credit cap" in by_key and by_key["missing.preferred credit cap"].kind == "OPEN_QUESTION"
    assert "missing.CPI" not in by_key                       # the gradesheet gave it
    assert by_key["starting_report"].value["assessment_id"] == rep["assessment_id"]

    # the deferred diagnostic is a card whose "yes" books a check on topics that teach the selected skills
    qs = [q for q in orc.state.load(sid)["questions"].values() if q["about"] == "assessment.onboarding_diagnostic"]
    assert len(qs) == 1
    cmd = qs[0]["option_commands"]["Yes, book it"]
    assert cmd["command"] == "ASSESS.schedule" and cmd["args"]["topic_ids"]
    assert all(t in orc.engines.kb.topics for t in cmd["args"]["topic_ids"])
    # weekly hours were given, so no card asks for them
    assert not [q for q in orc.state.load(sid)["questions"].values() if q["about"] == "preferences.hours_per_week"]

    # the first plan is built at handoff, from the goal onboarding wrote
    handoff = orc.state.load(sid)["onboarding_handoffs"][f"onboarding:{rep['assessment_id']}#v1"]
    assert handoff["plan_built"], handoff.get("plan_error")
    assert orc.engines.current_plan(sid) is not None

    # audited, and the panel shows the entries as the student's own
    rows = [r for r in orc.audit.rows(sid, 50) if r.decision_rule == "ONBOARDING_HANDOFF"]
    assert len(rows) == 1 and rows[0].outcome == "APPLIED"


def test_handoff_is_idempotent_and_a_newer_report_supersedes_only_changes(onboarded):
    orc, svc, view = onboarded
    sid = view.progress["student_id"]
    rep = svc.latest_report(sid)
    rep.pop("handoff")
    n_before = len(orc.persona.all(sid))
    again = orc.ingest_onboarding(rep)
    assert again["status"] == "already_handed_off" and len(orc.persona.all(sid)) == n_before

    v2 = {**rep, "assessment_version": 2,
          "constraints_and_preferences": {**rep["constraints_and_preferences"], "hours_per_week": 8.5,
                                          "credit_cap_preferred": 45}}
    out = orc.ingest_onboarding(v2)
    assert out["status"] == "handed_off" and len(out["entries_written"]) == 3   # hours, new cap, starting report
    live = {e.value["onboarding_key"]: e for e in orc.persona.all(sid, include_retired=False)
            if e.provenance.source == "ONBOARDING"}
    assert live["hours_per_week"].value["value"] == 8.5 and live["hours_per_week"].version == 2
    assert live["credit_cap"].value["value"] == 45
    assert "missing.preferred credit cap" not in live                           # answered since: fulfilled
    old = [e for e in orc.persona.all(sid) if e.value.get("onboarding_key") == "missing.preferred credit cap"]
    assert old and old[0].status == "FULFILLED"
    assert live["interests"].version == 1                                       # unchanged entries stay as they were


def test_onboarding_events_reach_the_orchestrator_bus_once(onboarded):
    """D40: every onboarding.event row of the commit is published on the bus right after the commit, marked
    delivered, and a redelivered row has no second effect."""
    orc, svc, view = onboarded
    sid = view.progress["student_id"]
    assert view.progress["events"] == {"delivered": 5, "failed": 0}
    rows = svc.store.conn().execute("SELECT * FROM onboarding.event WHERE session_id = %s ORDER BY event_id",
                                    (view.session_id,)).fetchall()
    assert len(rows) == 5 and all(r["delivered_at"] is not None and r["attempts"] == 1 for r in rows)
    got = {e.event_type: e for e in orc.bus.history(sid) if e.payload.get("source") == "onboarding"
           and "onboarding_event_id" in e.payload}
    assert set(got) == {"profile.changed", "goal.changed", "preferences.changed", "evidence.recorded",
                        "onboarding.completed"}
    assert got["goal.changed"].payload["summary"]["goals"]                     # the row's payload travels along
    assert got["onboarding.completed"].session_id == view.session_id

    n = len(orc.bus.history(sid))
    assert orc.receive_onboarding_event(dict(rows[0]))["status"] == "duplicate"
    assert len(orc.bus.history(sid)) == n
    assert svc.deliver_events() == {"delivered": 0, "failed": 0}           # nothing left
    with pytest.raises(ValueError):
        orc.receive_onboarding_event({**rows[0], "event_id": 10**9, "topic": "something.else"})


def test_a_failed_event_delivery_is_kept_and_retried(onboarded):
    orc, svc, view = onboarded
    sid = view.progress["student_id"]
    c = svc.store.conn()
    c.execute("UPDATE onboarding.event SET delivered_at = NULL, attempts = 0 WHERE session_id = %s",
              (view.session_id,))
    key_rows = c.execute("SELECT event_id FROM onboarding.event WHERE session_id = %s", (view.session_id,)).fetchall()
    orc.state.update(sid, lambda d: d.__setitem__("processed_keys", [
        k for k in d["processed_keys"] if k not in {f"onboarding_event:{r['event_id']}" for r in key_rows}]))

    def down(row):
        raise ConnectionError("bus down")
    svc.event_sink = down
    assert svc.deliver_events() == {"delivered": 0, "failed": 5}
    r = c.execute("SELECT attempts, last_error, delivered_at FROM onboarding.event WHERE session_id = %s LIMIT 1",
                  (view.session_id,)).fetchone()
    assert r["attempts"] == 1 and "bus down" in r["last_error"] and r["delivered_at"] is None
    svc.event_sink = orc.receive_onboarding_event
    assert svc.deliver_events() == {"delivered": 5, "failed": 0}


def test_a_failed_handoff_stays_pending_and_the_sweep_retries_it(tmp_path, clock, seeded_db_url):
    from onboarding.service import OnboardingService
    from onboarding.similarity import build_index
    from onboarding.tests.conftest import INDEX_CFG, write_vectors
    from onboarding.tests.test_onboarding_db import drive, pick

    write_vectors(seeded_db_url)
    build_index(seeded_db_url, cfg=INDEX_CFG)
    orc = _pg_orchestrator(tmp_path, clock, seeded_db_url)

    def broken(report):
        raise RuntimeError("orchestrator down")
    svc = OnboardingService(seeded_db_url, clock=orc.clock, on_commit=broken)
    view, _ = drive(svc, svc.start(), {"consent_uploads": pick("no"), "programme": pick("BTECH_CHE"),
                                       "review": pick("build")})
    assert view.done and view.progress["handoff"] == "pending"        # the commit stands
    sid = view.progress["student_id"]
    rep = svc.latest_report(sid)
    assert rep["handoff"]["handed_off_at"] is None and "orchestrator down" in rep["handoff"]["last_error"]

    svc.on_commit = orc.ingest_onboarding
    swept = svc.hand_off_pending()
    assert [s["status"] for s in swept] == ["handed_off"]
    assert svc.latest_report(sid)["handoff"]["handed_off_at"] is not None
    assert svc.hand_off_pending() == []
    svc.close()
