"""D33: the assessment engine runs on the shared database: the recommender's skills and goals, the catalogue's
syllabi and the goal workbooks as grounding, priors from the shared student record, its own state in the
``assessment`` schema, and results flowing back to the recommender with no translation table."""
from __future__ import annotations

import psycopg
import pytest

from assessment_agent import catalog as CAT
from assessment_agent.config import LLMSettings
from assessment_agent.schemas import item_from_llm
from assessment_agent.service import AssessmentService, ServiceError

FAKE = LLMSettings(model="fake/model", api_key="x", api_keys=["x"], models=["fake/model"])


def sql(url, q, args=()):
    with psycopg.connect(url, autocommit=True) as c:
        cur = c.execute(q, args)
        return cur.fetchall() if cur.description else None


@pytest.fixture(scope="module")
def ro(seeded_ro_url):
    svc = AssessmentService(conninfo=seeded_ro_url)
    svc.data()
    yield svc
    svc.store.close()


@pytest.fixture
def svc(seeded_db_url):
    a = AssessmentService(conninfo=seeded_db_url, settings=FAKE)
    yield a
    a.store.close()


# --------------------------------------------------------------------------- catalogue and grounding
def test_catalogue_is_the_recommenders_skills_and_goals(ro):
    cat = ro.catalog
    kinds = {s.kind for s in cat.skills.values()}
    assert kinds >= {"HARD", "NONCOURSE", "COURSE"}
    assert cat.family("sk_psychology") == "verbal"  # a SOFT engine skill
    assert cat.skills["sk_heat_transfer"].family == "quant" and cat.skills["sk_programming"].family == "code"
    assert cat.family("nc_national_general_studies") == "verbal"
    # the survey goal with no profile before D30 now has one, with essential non-course skills
    upsc = cat.goals["survey:upsc"]
    assert upsc.targets and upsc.essential and all(1 <= t <= 3 for t in upsc.targets.values())
    assert cat.goals["g_gate_che"].targets["sk_thermo"] == 3  # target_level 3.0 -> the high band
    # a course maps to its engine skill first, then the central map's course skills
    assert cat.skills_for_course("CHE212")[0] == "sk_heat_transfer"
    assert any(s.startswith("cs_") for s in cat.skills_for_course("CHE212"))


def test_chunks_are_catalogue_syllabi_and_workbook_topics_never_nptel(ro):
    kb = ro.kb
    che212 = kb.by_course("CHE212")
    assert che212.source_type == "course_topics" and "Heat Exchanger Design" in che212.topics
    assert che212.origin == "kb.catalogue_course#CHE212"
    assert kb.report["courses"] > 1000  # every department, not only the old 45-course ChE CSV
    wb = [c for c in kb.chunks if c.source_type == "roadmap"]
    assert len(wb) > 1000 and all(c.origin.startswith("kb.workbook_topic#") for c in wb)
    gs = kb.retrieve("nc_national_general_studies")
    assert gs and gs[0].source_type == "roadmap"
    assert not [c for c in kb.chunks if "nptel" in (c.provider + c.origin).lower()]  # user decision (D33)
    # a skill with no chunk gets the catalogue outline, flagged builtin
    lonely = next(s for s in ro.catalog.skills if not kb._by_skill.get(s))
    assert kb.retrieve(lonely)[0].chunk_id.startswith("builtin:")


# --------------------------------------------------------------------------- the shared student record
def test_priors_come_from_recommender_mastery_and_grades(ro):
    p = ro._profile("S2001")  # GATE ChE; MTH102 completed; recommender mastery for sk_eng_math
    layers = [x["layer"] for x in p.priors["sk_eng_math"].sources]
    assert "recommender_mastery" in layers and "course_grade:MTH102" in layers
    assert p.goals == ["g_gate_che"] and "sk_thermo" in p.scope
    with pytest.raises(FileNotFoundError):
        ro._profile("NOBODY")


def test_register_needs_the_shared_record(svc):
    with pytest.raises(ServiceError) as e:
        svc.register_student("NOBODY")
    assert e.value.code == "NOT_FOUND"
    r = svc.register_student("S1024", {"skill_prog_level": 3})  # an old survey profile is ignored, not refused
    assert r["profile_ignored"] and r["summary"]["goals"][0]["goal_id"] == "g_software_sde"
    assert sql(svc.conninfo, "SELECT count(*) FROM assessment.engine_state")[0][0] == 1


def test_a_non_course_goal_gets_verbal_items_on_its_own_skills(svc):
    from recommendation_system.src.pg_store import PgStore
    from recommendation_system.src.service import RecommendationService

    rec = RecommendationService(store=PgStore(svc.conninfo))
    rec.switch_goal("S2001", "survey:upsc", "G9", "2027-12-31", now="2027-02-15T08:00:00+05:30")
    bp = svc.build_blueprint("S2001", "warmup")
    skills = {s["skill"] for s in bp["slots"]}
    assert skills and all(s.startswith("nc_") or s.startswith("sk_") for s in skills)
    nc = [s for s in bp["slots"] if s["skill"].startswith("nc_")]
    assert nc and {s["format"] for s in nc} <= {"mcq_4", "short_text"}  # verbal family: no calculations


# --------------------------------------------------------------------------- the engine's own tables
def _item(skill="sk_programming", course="CHE642A", topic="Newton Raphson"):
    return item_from_llm({
        "stem": "What does this print?\n```python\nx = 2\nfor i in range(3):\n    x = x * 2\nprint(x)\n```",
        "skill_ids": {"primary": skill, "secondary": "sk_numerical"},
        "layers": [{"layer": "L2", "skill_id": skill}, {"layer": "L4", "skill_id": skill}],
        "source_ref": f"course:{course}", "course_code": course, "topic": topic, "answer_key": "A",
        "expected_time_s": 60, "explanation": "doubles", "hints": ["h"],
        "options": [{"id": "A", "text": "16", "correct": True},
                    {"id": "B", "text": "8", "correct": False, "failed_layer": "L4"},
                    {"id": "C", "text": "6", "correct": False, "failed_layer": "L2"},
                    {"id": "D", "text": "12", "correct": False, "failed_layer": "L4"}]},
        {"student_id": "S1024", "assessment_type": "practice", "skill": skill, "format": "mcq_4", "bloom_level": 2,
         "difficulty_band": "medium", "course_code": course, "topic": topic, "max_item_time_s": 600},
        {"model": "test"})


def test_sessions_attempts_and_history_live_in_postgres(svc):
    svc.data()
    items = []
    for i in range(2):
        it = _item()
        it.item_id, it.status = f"db-mcq-{i}", "validated"
        svc.store.save_item(it)
        items.append(it)
    ses = svc.start_session("S1024", "practice", [i.item_id for i in items], serve="fixed")["session_id"]
    for it in items:
        svc.next_item("S1024", ses)
        svc.submit_attempt("S1024", ses, it.item_id, {"option_chosen": "A", "response_time_s": 30, "confidence": 2})
    svc.finish_session("S1024", ses)
    url = svc.conninfo
    rows = sql(url, "SELECT seq, score, evidence_weight FROM assessment.attempt WHERE session_id = %s ORDER BY seq",
               (ses,))
    assert [r[0] for r in rows] == [1, 2] and all(r[1] == 1.0 for r in rows)
    svc.store.save_session(svc.store.load_session("S1024", ses))  # re-saving never duplicates an attempt
    assert sql(url, "SELECT count(*) FROM assessment.attempt")[0][0] == 2
    assert sql(url, "SELECT status FROM assessment.session WHERE session_id = %s", (ses,))[0][0] == "finished"
    assert sql(url, "SELECT count(*) FROM assessment.engine_state_history WHERE student_id = 'S1024'")[0][0] >= 2
    assert svc.list_items("S1024", skill="sk_programming")["count"] == 2


def test_catalogue_edits_reach_the_engine_without_a_restart(svc):
    assert "Brand new topic" not in svc.kb.by_course("CHE212").topics
    sql(svc.conninfo, "UPDATE kb.catalogue_course SET topics = topics || '[\"Brand new topic\"]'::jsonb, "
                      "origin = 'admin' WHERE code = 'CHE212'")
    svc._fp_checked = 0.0  # skip the throttle
    assert "Brand new topic" in svc.kb.by_course("CHE212").topics


def test_results_reach_the_recommender_on_the_same_skills(svc):
    """A5: the bridge pushes evidence keyed by the catalogue's ids into a Postgres recommender, which knows them
    (nc_* / cs_* are derived engine skills, D30 / D33), and the plan replans."""
    from agent_gateway.bridge import AssessmentRecommendationBridge
    from recommendation_system.src.pg_store import PgStore
    from recommendation_system.src.service import RecommendationService

    svc.data()
    rec = RecommendationService(store=PgStore(svc.conninfo))
    rec.replan("S1024", "initial", now="2027-02-15T08:00:00+05:30")
    cs = next(s for s in CAT.get().skills_for_course("CHE212") if s.startswith("cs_"))
    ids = []
    for i in range(3):
        it = _item(skill=cs, course="CHE212", topic="Heat Exchanger Design")
        it.item_id, it.status = f"db-cs-{i}", "validated"
        svc.store.save_item(it)
        ids.append(it.item_id)
    ses = svc.start_session("S1024", "practice", ids, serve="fixed")["session_id"]
    for iid in ids:
        svc.next_item("S1024", ses)
        svc.submit_attempt("S1024", ses, iid, {"option_chosen": "A", "response_time_s": 30, "confidence": 2})
    svc.finish_session("S1024", ses)
    out = AssessmentRecommendationBridge(svc, rec).push("S1024", now="2027-02-15T09:00:00+05:30")
    p = out["payload"]
    assert {e["skill_id"] for e in p["evidence"]} == {cs, "sk_numerical"} and not p["unknown_skills"]
    assert p["skills"][cs]["p_mastery"] > 0  # three engaged attempts: P(L) goes across
    assert out["recommendation"]["replan"]["event"] == "evidence.recorded"
    assert rec.store.load_student("S1024").mastery.skills[cs].has_practice
