"""The onboarding router mounted in the orchestrator API: /api/onboarding/..., behind the service key."""
from __future__ import annotations

from fastapi.testclient import TestClient

from orchestrator.api.app import Auth, create_app


def test_onboarding_routes_are_mounted_behind_the_service_key(h, seeded_db_url):
    from onboarding.service import OnboardingService
    from onboarding.similarity import build_index
    from onboarding.tests.conftest import INDEX_CFG, write_vectors

    write_vectors(seeded_db_url)
    build_index(seeded_db_url, cfg=INDEX_CFG)
    made = []

    def factory():
        made.append(1)
        return OnboardingService(seeded_db_url, clock=h.orc.clock)

    app = create_app(h.orc, run_scheduler=False, auth=Auth("svc", {"S1024": "k1024"}), onboarding=factory)
    c = TestClient(app)
    assert not made                                  # the service is made on first use, not at startup
    assert c.post("/api/onboarding/sessions", json={}).status_code == 401
    assert c.post("/api/onboarding/sessions", json={}, headers={"X-API-Key": "k1024"}).status_code == 403

    svc_h = {"X-API-Key": "svc"}
    r = c.post("/api/onboarding/sessions", json={}, headers=svc_h)
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["question"]["id"] == "consent_uploads" and made == [1]
    sid = view["session_id"]
    r = c.post(f"/api/onboarding/sessions/{sid}/answers", headers=svc_h,
               json={"question_id": "consent_uploads", "selected": ["maybe"]})
    assert r.status_code == 422                       # validation errors come back as 422 with the message
    r = c.post(f"/api/onboarding/sessions/{sid}/answers", headers=svc_h,
               json={"question_id": "consent_uploads", "selected": ["no"]})
    assert r.status_code == 200 and r.json()["question"]["id"] == "programme"
    assert c.get("/api/onboarding/sessions/onb_missing", headers=svc_h).status_code == 404
    hits = c.get("/api/onboarding/similarity", params={"q": "quantitative trading", "kinds": "track,career"},
                 headers=svc_h).json()
    assert hits and "quant" in hits[0]["label"].lower()
    assert "/api/onboarding/sessions" in c.get("/openapi.json").json()["paths"]
    assert made == [1]

    # the handoff to Personalize is wired (D39): commits call the kernel, the scheduler retries pending reports
    assert app.state.onboarding.on_commit == h.orc.ingest_onboarding
    assert app.state.onboarding_sweep in h.orc.scheduler.periodic
    tick = c.post("/api/scheduler/tick", headers=svc_h).json()
    assert tick["periodic"] == [[]]                   # nothing pending
    assert c.get("/api/onboarding/students/S9999/report", headers=svc_h).status_code == 404


def test_onboarding_can_be_switched_off(h, monkeypatch):
    monkeypatch.setenv("ORCH_ONBOARDING", "0")
    c = TestClient(create_app(h.orc, run_scheduler=False))
    assert c.post("/api/onboarding/sessions", json={}).status_code == 404
