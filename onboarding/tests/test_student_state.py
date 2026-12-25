"""Onboarding feeds the student state the engines read (D41): each engine's own reader sees what the student said,
in its own vocabulary.

- recommender: engine course codes, remaining slot credits net of completed courses, a plan that does not repeat a
  completed course, engine term labels;
- store: evidence_strength per course record (typed rows self-declared) that survives the engine's own saves;
- assessment engine: a self-report prior weighed as a self-report, and an ordinary estimate once evidence replaces it.
"""
from __future__ import annotations

from onboarding.models import NOT_SURE, AnswerIn
from onboarding.tests.test_onboarding_db import drive, pick

# Engine KB (placeholder) codes have no section letter; a real sheet often has one. HSS999 is in no KB.
LEDGER = """MTH102A A 2026-EVEN
CHE211A B 2026-EVEN
CHE111 C 2025-ODD
CS201 A 2026-EVEN
HSS999 B 2026-EVEN
CHE212A F 2026-EVEN
CHE221"""


def _onboard(svc):
    policy = {
        "consent_uploads": pick("no"), "programme": pick("BTECH_CHE"), "year_of_study": pick("2"),
        "manual_courses": lambda q: AnswerIn(question_id=q.id, value=LEDGER),
        "cpi": lambda q: AnswerIn(question_id=q.id, selected=[NOT_SURE]),
        "goal_mode": pick("know"),
        "goal_text": lambda q: AnswerIn(question_id=q.id, value="software engineer"),
        "hours_per_week": pick("5"),
        "skills_known": lambda q: AnswerIn(question_id=q.id, selected=[q.options[0].value, q.options[1].value]),
        "skill_confidence:*": lambda q: AnswerIn(question_id=q.id, selected=["1"]),
        "diagnostic_offer": pick("no"), "review": pick("build"),
    }
    view, seen = drive(svc, svc.start(), policy)
    assert view.done
    return view


def test_profile_ledger_and_slots_in_the_engines_vocabulary(svc, conn):
    from recommendation_system.src.pg_store import PgStore
    view = _onboard(svc)
    sid = view.progress["student_id"]
    st = PgStore(svc.conninfo).load_inputs(sid)
    p = st.profile

    # the running term, in the engines' labels (clock 2026-11-26: Jul-Dec 2026 is 2026-ODD)
    assert p.current_term == "2026-ODD" and p.current_year == 2
    assert p.cpi == 0.0                                                   # not known (the store's convention)
    done = {c.code: c for c in p.completed_courses}
    assert {"MTH102", "CHE211", "CHE111", "CS201", "HSS999"} <= set(done)  # engine spelling where the KB has one
    assert done["MTH102"].model_extra["sheet_code"] == "MTH102A"
    assert [b.code for b in p.backlogs] == ["CHE212"] and p.current_courses == ["CHE221"]
    # programme slots (DC 56, DE 20, OE 15) minus completed engine courses: MTH102, CHE211, CHE111 are DC 4 each,
    # CS201 is OE 3; HSS999 is in no KB, so it is reported, not placed
    assert p.remaining_slot_credits == {"DC": 44, "DE": 20, "OE": 12}
    rep = svc.latest_report(sid)
    assert any("HSS999" in a for a in rep["assumptions_and_conflicts"])

    # every typed row is self-declared (PS 2.2), and an engine save keeps it so
    rows = conn.execute("SELECT code, evidence_strength FROM student.course_record WHERE student_id = %s "
                        "AND invalid_at IS NULL", (sid,)).fetchall()
    assert rows and {r["evidence_strength"] for r in rows if r["code"] != "CHE221"} == {"self_declared"}
    store = PgStore(svc.conninfo)
    store.save_profile(sid, store.load_inputs(sid).profile)               # the recommender rewriting the profile
    rows2 = conn.execute("SELECT code, evidence_strength FROM student.course_record WHERE student_id = %s "
                         "AND invalid_at IS NULL AND status = 'completed'", (sid,)).fetchall()
    assert {r["evidence_strength"] for r in rows2} == {"self_declared"}


def test_the_recommender_plans_from_it_without_repeating_completed_courses(svc):
    from recommendation_system.src.pg_store import PgStore
    from recommendation_system.src.service import RecommendationService
    view = _onboard(svc)
    sid = view.progress["student_id"]
    rec = RecommendationService(store=PgStore(svc.conninfo))
    rec.replan(sid, "initial", now="2026-11-26T10:00:00+05:30", include_plan=False)
    plan = rec.get_plan(sid)["plan"]
    planned = {c["code"] for t in plan["semester_plan"]["terms"] for c in t["courses"]}
    assert planned and not planned & {"MTH102", "CHE211", "CHE111", "CS201"}
    from recommendation_system.src.terms import term_key
    assert all(term_key(t["term"]) >= term_key("2026-ODD") for t in plan["semester_plan"]["terms"])


def test_self_report_priors_are_weighed_as_beliefs_until_evidence_replaces_them(svc):
    from assessment_agent import catalog as CAT
    from assessment_agent import db as ADB
    from assessment_agent import profile as AP
    from recommendation_system.src.pg_store import PgStore
    from recommendation_system.src.service import RecommendationService

    view = _onboard(svc)
    sid = view.progress["student_id"]
    store = PgStore(svc.conninfo)
    m = store.load_inputs(sid).mastery
    claimed = [k for k, v in m.skills.items() if (v.model_extra or {}).get("basis") == "self_report"]
    assert claimed
    sk = claimed[0]
    assert m.skills[sk].p_mastery < 0.7                     # a confidence of 1 is no reason to skip content

    CAT.install(ADB.load(svc.conninfo, store).catalog)
    pri = AP.from_record(ADB.load_student(store, sid)).priors[sk]
    layer = next(s for s in pri.sources if s["layer"] in ("self_report_mastery", "recommender_mastery"))
    assert layer["layer"] == "self_report_mastery" and layer["n"] == 1.0

    # tested evidence from the bridge carries no estimate (D36: the BKT value is never copied here), so the stored
    # number is still the self-report and keeps its marker
    RecommendationService(store=store).record_evidence(sid, skills={sk: {"has_practice": True}},
                                                       now="2026-11-26T09:00:00+05:30", replan=False)
    assert (store.load_inputs(sid).mastery.skills[sk].model_extra or {}).get("basis") == "self_report"

    # a real estimate replaces the prior: the marker goes, and it is weighed as an estimate again
    RecommendationService(store=store).record_evidence(sid, skills={sk: {"p_mastery": 0.6, "has_theory": True}},
                                                       now="2026-11-26T10:00:00+05:30", replan=False)
    after = store.load_inputs(sid).mastery.skills[sk]
    assert "basis" not in (after.model_extra or {}) and after.p_mastery == 0.6
    pri2 = AP.from_record(ADB.load_student(store, sid)).priors[sk]
    assert next(s for s in pri2.sources if s["layer"].endswith("mastery"))["layer"] == "recommender_mastery"
