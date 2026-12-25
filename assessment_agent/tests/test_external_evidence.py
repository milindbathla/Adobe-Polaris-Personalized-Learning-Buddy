"""D52: evidence from another engine (teach-back) reaches the assessment engine's mastery, once, through the service
API and the gateway tool."""
from __future__ import annotations

import psycopg
import pytest

from assessment_agent.config import LLMSettings
from assessment_agent.service import AssessmentService, ServiceError

FAKE = LLMSettings(model="fake/model", api_key="x", api_keys=["x"], models=["fake/model"])
SKILL = "sk_heat_transfer"


def sql(url, q, args=()):
    with psycopg.connect(url, autocommit=True) as c:
        cur = c.execute(q, args)
        return cur.fetchall() if cur.description else None


@pytest.fixture
def svc(seeded_db_url):
    a = AssessmentService(conninfo=seeded_db_url, settings=FAKE)
    yield a
    a.store.close()


def _signal(svc, sid, skill):
    return next((s for s in svc.get_signals(sid)["skills"] if s["skill"] == skill), None)


def item(eid, y, w=0.6, bloom=4):
    return {"evidence_id": eid, "skill_id": SKILL, "y": y, "w": w, "bloom_level": bloom,
            "observed_at": "2027-02-15T10:00:00+05:30", "detail": {"session_id": "s-test"}}


def test_a_strong_result_raises_mastery_and_a_weak_one_lowers_it(svc):
    before = _signal(svc, "S1024", SKILL)        # a skill outside the student's scope is not listed until it is met
    up = svc.record_external_evidence("S1024", "teachback", [item("tb:s1:sk", 0.95)])
    a = up["applied"][0]
    assert a["p_after"] > a["p_before"]
    if before is not None:
        assert a["p_before"] == pytest.approx(before["p_mastery"], abs=1e-3)
    mid = _signal(svc, "S1024", SKILL)
    assert mid["p_mastery"] == pytest.approx(a["p_after"], abs=1e-3)
    assert mid["n_attempts_total"] == (before["n_attempts_total"] if before else 0) + 1  # one scored outcome
    down = svc.record_external_evidence("S1024", "teachback", [item("tb:s2:sk", 0.05)])["applied"][0]
    assert down["p_after"] < down["p_before"]
    rows = sql(svc.conninfo, "SELECT evidence_id, p_before, p_after, bloom_level FROM assessment.external_evidence "
                             "ORDER BY applied_at, evidence_id")
    assert [r[0] for r in rows] == ["tb:s1:sk", "tb:s2:sk"] and rows[0][3] == 4


def test_the_same_evidence_twice_changes_nothing(svc):
    first = svc.record_external_evidence("S1024", "teachback", [item("tb:dup", 0.9)])
    state = sql(svc.conninfo, "SELECT state FROM assessment.engine_state WHERE student_id = 'S1024'")[0][0]
    again = svc.record_external_evidence("S1024", "teachback", [item("tb:dup", 0.9)])
    assert again["applied"] == [] and again["duplicate"][0]["p_after"] == first["applied"][0]["p_after"]
    assert sql(svc.conninfo, "SELECT state FROM assessment.engine_state WHERE student_id = 'S1024'")[0][0] == state
    assert sql(svc.conninfo, "SELECT count(*) FROM assessment.external_evidence")[0][0] == 1
    # the same id from another source is different evidence
    assert svc.record_external_evidence("S1024", "other_engine", [item("tb:dup", 0.9)])["applied"]


def test_a_student_with_no_engine_state_gets_one_from_the_priors(svc):
    assert sql(svc.conninfo, "SELECT count(*) FROM assessment.engine_state WHERE student_id = 'S1024'")[0][0] == 0
    svc.record_external_evidence("S1024", "teachback", [item("tb:first", 0.8)])
    assert sql(svc.conninfo, "SELECT count(*) FROM assessment.engine_state WHERE student_id = 'S1024'")[0][0] == 1


def test_bad_input_is_refused_and_writes_nothing(svc):
    with pytest.raises(ServiceError) as e:
        svc.record_external_evidence("S1024", "teachback", [item("a", 0.5), {**item("b", 0.5), "skill_id": "sk_nope"}])
    assert e.value.code == "UNKNOWN_SKILL"
    with pytest.raises(ServiceError) as e:
        svc.record_external_evidence("S1024", "teachback", [item("a", 1.5)])
    assert e.value.code == "INVALID_REQUEST"
    with pytest.raises(ServiceError):
        svc.record_external_evidence("S1024", "Teach Back!", [item("a", 0.5)])
    with pytest.raises(FileNotFoundError):  # the gateway reports NOT_FOUND
        svc.record_external_evidence("NOBODY", "teachback", [item("a", 0.5)])
    assert sql(svc.conninfo, "SELECT count(*) FROM assessment.external_evidence")[0][0] == 0
    assert sql(svc.conninfo, "SELECT count(*) FROM assessment.engine_state")[0][0] == 0


def test_the_gateway_tool_applies_it_and_reports_errors(svc):
    from agent_gateway.app import build_registry
    from recommendation_system.src.pg_store import PgStore
    from recommendation_system.src.service import RecommendationService

    reg = build_registry(svc, RecommendationService(store=PgStore(svc.conninfo)), None, None)
    ok = reg.execute("assessment.record_external_evidence",
                     {"student_id": "S1024", "source": "teachback", "items": [item("tb:gw", 0.9)]}, "teachback")
    assert ok["ok"] and ok["result"]["applied"][0]["skill_id"] == SKILL
    bad = reg.execute("assessment.record_external_evidence",
                      {"student_id": "NOBODY", "source": "teachback", "items": [item("tb:gw2", 0.9)]}, "teachback")
    assert not bad["ok"] and bad["error"] == "NOT_FOUND"
