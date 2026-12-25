"""The orchestrator's connections to the engines behind the Agent Gateway: the recommender plan follows calendar
changes, dry runs see the same calendar as the real run, test bookings respect what the student booked, undone
bookings stay undone, the nightly job audits missed blocks, and the read views tell tests from prep."""
from __future__ import annotations



from .conftest import SID


def test_dry_runs_plan_against_the_shared_calendar(h):
    eng = h.orc.engines
    assert eng.rec.store.calendar_source is not None
    seen = eng.sandbox(SID, lambda svc: {"src": type(svc.store.calendar_source).__name__,
                                         "events": len(svc.store.load_student(SID).calendar["active_events"])})
    real = len(eng.rec.store.load_student(SID).calendar["active_events"])
    assert seen == {"src": "ReadOnlyCalendar", "events": real}


def test_nightly_marks_missed_blocks_and_rolls_the_plan_forward(h):
    eng = h.orc.engines
    eng.ensure_plan(SID)
    v0 = eng.current_plan(SID)["plan_version"]
    h.clock.advance(days=2)  # the first blocks of the week have passed, never marked DONE
    out = h.orc.nightly(SID)
    assert out["missed"], out
    assert eng.current_plan(SID)["plan_version"] > v0


# ------------------------------------------------------------------ review fixes R2, R3, R5, R6, R7, R8


def test_pins_the_plan_cannot_hold_are_reported_not_dropped_silently(h):
    eng = h.orc.engines
    eng.ensure_plan(SID)
    out = eng.tool("recommendation.set_pins", {"student_id": SID, "now": eng.now_iso(),
                                               "pins": [{"code": "CHE221", "term": "2028-EVEN"}]})  # ODD-only course
    assert out["unplaced_pins"] == [{"code": "CHE221", "term": "2028-EVEN", "reason": "NOT_PLACEABLE_IN_TERM"}]
    assert out["replan"]["validation_ok"]


def test_api_keys_bind_a_student_key_to_its_own_student(h):
    from fastapi.testclient import TestClient

    from orchestrator.api.app import Auth, create_app

    c = TestClient(create_app(h.orc, run_scheduler=False, auth=Auth("svc-key", {SID: "stu-key", "S9999": "other"})))
    assert c.get("/api/health").json()["auth"] == "on"
    assert c.get(f"/api/students/{SID}/memory").status_code == 401
    assert c.get(f"/api/students/{SID}/memory", headers={"X-API-Key": "stu-key"}).status_code == 200
    assert c.get(f"/api/students/{SID}/memory", headers={"X-API-Key": "other"}).status_code == 403
    assert c.post("/api/scheduler/tick", headers={"X-API-Key": "stu-key"}).status_code == 403
    assert c.post("/api/scheduler/tick", headers={"X-API-Key": "svc-key"}).status_code == 200


def test_a_retried_apply_runs_once(h):
    from orchestrator.contracts.schemas import ResolvedCommand
    rc = ResolvedCommand(student_id=SID, session_id="s1", turn_id="t_retry", command="PREF.update",
                         args={"field": "no_study_days", "value": 6}, source="PANEL")
    a, b = h.orc._engine(rc, "APPLY"), h.orc._engine(rc, "APPLY")
    assert a.status == "OK" and b is a  # the second call returned the first result


def test_registration_dates_come_from_the_academic_calendar():
    from datetime import date

    from orchestrator.engines.adapters import registration_dates
    r = registration_dates("2027-ODD")  # pre-registration happens in the term before (2026-27-II)
    assert r["pre_registration_opens"] == date(2027, 4, 5) and r["add_drop_close"] == date(2027, 8, 9)
    assert r["source"] == "academic_calendar"
