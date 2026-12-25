"""Give the made-up student DEMO-CHE-01 some activity history: four weeks of practice-quiz results on GATE skills
(improving, with one weak spot) and past study blocks, most done and two missed. Everything is invented.

Goes through the Agent Gateway's HTTP API (as the website does), so every write is validated, audited and replans
the way a real result would. Safe to re-run: evidence ids and event ids are fixed, repeats change nothing.

Run after scripts/demo/add_demo_che_student.py, with the gateway up (python -m agent_gateway):
    .venv/bin/python scripts/demo/add_demo_che_activity.py
"""
import json
import os
import sys
import urllib.error
import urllib.request

GW = os.getenv("BUDDY_GATEWAY_URL", "http://127.0.0.1:8100").rstrip("/")
KEY = os.getenv("AGENT_API_KEY", "")
SID = "DEMO-CHE-01"
TZ = "+05:30"


def call(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(GW + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"content-type": "application/json", **({"x-api-key": KEY} if KEY else {})})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "error": e.read().decode()[:400]}


# (date, skill, score 0-1, bloom level). Scores rise over the weeks; reaction engineering stays weak on purpose.
QUIZZES = [
    ("2026-11-02", "sk_fluid_mech", 0.50, 2), ("2026-11-02", "sk_thermo", 0.60, 3),
    ("2026-11-09", "sk_fluid_mech", 0.60, 3), ("2026-11-09", "sk_heat_transfer", 0.65, 3),
    ("2026-11-09", "sk_reaction_eng", 0.35, 2),
    ("2026-11-16", "sk_fluid_mech", 0.70, 3), ("2026-11-16", "sk_mass_transfer", 0.62, 3),
    ("2026-11-16", "sk_eng_math", 0.75, 3),
    ("2026-11-23", "sk_fluid_mech", 0.80, 4), ("2026-11-23", "sk_thermo", 0.72, 3),
    ("2026-11-23", "sk_reaction_eng", 0.40, 2), ("2026-11-23", "sk_heat_transfer", 0.74, 4),
]

# (date, start hour, minutes, title, skill, status)
STUDY = [
    ("2026-11-03", 18, 45, "Fluid statics and manometers", "sk_fluid_mech", "DONE"),
    ("2026-11-05", 19, 40, "First law for open systems", "sk_thermo", "DONE"),
    ("2026-11-10", 18, 45, "Conduction through composite walls", "sk_heat_transfer", "DONE"),
    ("2026-11-12", 19, 30, "Rate laws and reactor basics", "sk_reaction_eng", "MISSED"),
    ("2026-11-17", 18, 50, "Bernoulli and pipe-flow losses", "sk_fluid_mech", "DONE"),
    ("2026-11-19", 19, 40, "Diffusion and Fick's law", "sk_mass_transfer", "DONE"),
    ("2026-11-21", 10, 60, "GATE maths: ODEs and linear algebra", "sk_eng_math", "DONE"),
    ("2026-11-24", 18, 45, "Convection correlations", "sk_heat_transfer", "DONE"),
    ("2026-11-26", 19, 30, "CSTR vs PFR design", "sk_reaction_eng", "MISSED"),
    ("2026-11-30", 8, 60, "GATE previous-year problems: heat and mass transfer", "sk_mass_transfer", "DONE"),
]


def quizzes() -> None:
    items = [{"evidence_id": f"demo-quiz-{d}-{sk}", "skill_id": sk, "y": y, "w": 0.8, "bloom_level": b,
              "observed_at": f"{d}T19:30:00{TZ}", "detail": {"kind": "practice_quiz", "note": "demo history"}}
             for d, sk, y, b in QUIZZES]
    r = call("POST", f"/assessment/students/{SID}/external-evidence", {"source": "practice", "items": items})
    if not r.get("ok"):
        sys.exit(f"quiz evidence failed: {r}")
    res = r["result"]
    print("quiz evidence:", {k: (len(v) if isinstance(v, list) else v) for k, v in res.items() if k != "student_id"})
    b = call("POST", "/bridge/assessment-to-recommendation",
             {"assessment_student_id": SID, "recommendation_student_id": SID, "min_attempts": 1})
    print("pushed to planner:", b.get("ok"), (b.get("result") or {}).get("replan", {}).get("committed", "")
          if b.get("ok") else b.get("error"))


def study() -> None:
    have = {e["event_id"]: e for e in call("GET", f"/calendar/students/{SID}/events")["result"]["events"]}
    made = marked = 0
    for d, h, mins, title, sk, status in STUDY:
        eid = f"demo_study_{d}_{sk}"
        ev = have.get(eid)
        if ev is None:
            end_h, end_m = divmod(h * 60 + mins, 60)
            r = call("POST", f"/calendar/students/{SID}/events", {
                "event_id": eid, "student_id": SID, "type": "STUDY_BLOCK", "title": title, "lock": "FLEXIBLE",
                "start": f"{d}T{h:02d}:00:00{TZ}", "end": f"{d}T{end_h:02d}:{end_m:02d}:00{TZ}",
                "student_requested": True, "links": {"skill_ids": [sk], "goal_ids": ["g_gate_che"]}})
            if not r.get("ok"):
                sys.exit(f"create {eid} failed: {r}")
            ev, made = r["result"].get("event", r["result"]), made + 1
        if ev.get("status") != status:
            r = call("PATCH", f"/calendar/students/{SID}/events/{eid}", {
                "student_id": SID, "event_id": eid, "patch": {"status": status},
                "expected_version": ev.get("version", 1), "student_requested": True})
            if not r.get("ok"):
                sys.exit(f"mark {eid} {status} failed: {r}")
            marked += 1
    print(f"study blocks: {made} created, {marked} marked done/missed, {len(STUDY)} in history")


if __name__ == "__main__":
    quizzes()
    study()
