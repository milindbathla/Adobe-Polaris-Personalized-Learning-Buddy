"""Institute-wide engine courses and branch-relative DC / DE / OE (backend/app/ingest/engine_courses.py, D48,
KB_COURSE_DC_DE_OE_SOLUTION.md)."""
from __future__ import annotations

import json

import psycopg
import pytest

from backend.app.ingest import engine_courses as EC
from kb_builder import engine_kb
from recommendation_system.src.models import (Course, earliest_semester_for, effective_course_type,
                                              is_compulsory_for, student_dept_of, template_semester_for)

CFG = json.loads(EC.CONFIG.read_text(encoding="utf-8"))


def count(url: str, sql: str) -> int:
    with psycopg.connect(url) as c:
        return c.execute(sql).fetchone()[0]


# ---------------------------------------------------------------- slot resolution
def test_programme_ids_name_their_department():
    assert [student_dept_of(p) for p in ("BTECH_CHE", "CHE:BT", "BS_MTH", "", None)] == ["CHE", "CHE", "MTH", "",
                                                                                          ""]


def test_a_course_without_branch_fields_keeps_its_stored_type():
    # the placeholder and che_bt JSON KBs the suites use: nothing changes
    c = Course(code="CS345", title="Algorithms", dept="CSE", credits=9, type="OE", template_semester=0)
    assert effective_course_type(c, "BTECH_CHE") == "OE" == effective_course_type(c, "BTECH_CSE")
    d = Course(code="CHE212", title="x", dept="ChE", credits=4, type="DC", compulsory=True, template_semester=4)
    assert effective_course_type(d, "BTECH_CHE") == "DC" and template_semester_for(d, "BTECH_CHE") == 4
    assert is_compulsory_for(d, "BTECH_CSE") is True  # legacy flag, programme-blind as before


def test_the_same_course_fills_a_different_slot_per_programme():
    cs330 = Course(code="CS330", title="Operating Systems", dept="CSE", credits=9, type="DC",
                   template_semesters={"BTECH_CSE": 5, "CSE:BT": 5}, slot_for={"BTECH_CSE": "DC"},
                   earliest_semester=5)
    cs671 = Course(code="CS671", title="NLP", dept="CSE", credits=9, type="DE", template_semesters={},
                   slot_for={}, earliest_semester=5)
    mth111 = Course(code="MTH111", title="Calculus", dept="MTH", credits=6, type="IC",
                    template_semesters={"BTECH_CHE": 1, "BTECH_CSE": 1}, slot_for={"BTECH_CHE": "IC"})
    psy = Course(code="PSY151", title="Psychology", dept="HSS", credits=9, type="HSS", template_semesters={},
                 slot_for={})
    assert [effective_course_type(cs330, p) for p in ("BTECH_CSE", "BTECH_CHE", "CSE:BT")] == ["DC", "OE", "DC"]
    assert [effective_course_type(cs671, p) for p in ("BTECH_CSE", "BTECH_CHE")] == ["DE", "OE"]
    assert effective_course_type(mth111, "BTECH_ME") == "IC" and effective_course_type(psy, "BTECH_CHE") == "HSS"
    assert template_semester_for(cs330, "BTECH_CSE") == 5 and template_semester_for(cs330, "BTECH_CHE") == 0
    assert is_compulsory_for(cs330, "BTECH_CSE") and not is_compulsory_for(cs330, "BTECH_CHE")
    # a template course follows its template; as somebody else's elective it waits for semester 5
    assert earliest_semester_for(cs330, "BTECH_CSE") == 0 and earliest_semester_for(cs330, "BTECH_CHE") == 5
    assert effective_course_type(cs330, None) == "DC"  # no programme: the stored type


# ---------------------------------------------------------------- the build
def _inputs(catalogue=None):
    progs = json.loads((EC.REPO / CFG["programmes_file"]).read_text(encoding="utf-8"))
    placeholder = json.loads((EC.REPO / "recommendation_system" / "data" / "kb" / "competency.json")
                             .read_text(encoding="utf-8"))["topics"]
    return {"catalogue": catalogue or {}, "parity": {}, "offered_credits": {}, "hard_prereqs": {}, "skill_map": {},
            "minors": {}, "engine_skills": [], "placeholder_topics": placeholder, "templates": progs["templates"]}


@pytest.fixture(scope="module")
def built():
    cat = {"CS671": {"code": "CS671", "title": "NATURAL LANGUAGE PROCESSING", "dept": "CSE", "credits": {"C": "9"},
                     "credits_total": 9, "catalogue_year": "2026"},
           "PSY151": {"code": "PSY151", "title": "Introduction to Psychology", "dept": "HSS", "credits": {},
                      "credits_total": 9, "catalogue_year": "2026"},
           "XYZ999": {"code": "XYZ999", "title": "No credits", "dept": "CSE", "credits": {}, "credits_total": None,
                      "catalogue_year": "2026"}}
    return EC.build(_inputs(cat), CFG, engine_kb.build())


def test_every_ug_template_becomes_a_programme_and_che_stays_the_default(built):
    ids = [p.id for p in built["programmes"]]
    assert ids[0] == "BTECH_CHE" and len(ids) == 14 and {"BTECH_CSE", "BS_MTH", "BTECH_MTH"} <= set(ids)
    che = built["programmes"][0]
    assert che.total_credits_required == engine_kb.build()["structure"]["programme"]["total_credits_required"]


def test_courses_resolve_per_programme_as_the_design_doc_lists(built):
    by = {c.code: c for c in built["courses"]}
    want = {"BTECH_CHE": {"CHE212": "DC", "CHE642A": "DE", "CS345": "OE", "MTH111": "IC", "PSY151": "HSS"},
            "BTECH_CSE": {"CS345": "DC", "CS671": "DE", "CHE212": "OE", "CHE642A": "OE", "MTH111": "IC",
                          "PSY151": "HSS"}}
    got = {p: {k: effective_course_type(by[k], p) for k in ks} for p, ks in want.items()}
    assert got == want
    assert template_semester_for(by["CHE212"], "BTECH_CHE") == 4 and template_semester_for(by["CS330"], "BTECH_CSE") == 5
    assert by["CS330"].type == "DC" and by["CHE642A"].type == "DE"   # intrinsic: its own department's view
    assert "XYZ999" in built["summary"]["no_credits"]                  # not loaded, counted
    assert not any("template_semester" in (c.model_extra or {}) or "compulsory" in (c.model_extra or {})
                   for c in built["courses"])                          # only the per-programme fields


def test_placeholder_topics_move_to_real_courses(built):
    codes = {c.code for c in built["courses"]}
    moved = {t.id: t.course_code for t in built["topics"] if not t.id.startswith("topic:")}
    assert moved["t_conduction"] == "CHE212" and moved["t_graph_algos"] == "CS345"
    assert all(cc in codes for cc in moved.values() if cc)


# ---------------------------------------------------------------- database
def test_load_is_idempotent_and_the_engines_read_it(seeded, db_url):
    dry = EC.load(seeded, dry_run=True)
    assert dry["run"]["status"] != "failed", dry.get("error")
    assert count(db_url, "SELECT count(*) FROM kb.course WHERE invalid_at IS NULL AND extra ? 'slot_for'") == 0
    first = EC.load(seeded)
    assert first["run"]["status"] != "failed", first.get("error")
    assert count(db_url, "SELECT count(*) FROM kb.programme WHERE invalid_at IS NULL") == 14
    # the placeholder courses are invalidated, and no topic names a course the KB lacks
    assert count(db_url, "SELECT count(*) FROM kb.course WHERE invalid_at IS NULL AND code = 'CHE111'") == 0
    assert count(db_url, "SELECT count(*) FROM kb.topic t WHERE t.invalid_at IS NULL AND t.course_code IS NOT NULL "
                         "AND NOT EXISTS (SELECT 1 FROM kb.course c WHERE c.code = t.course_code AND "
                         "c.invalid_at IS NULL)") == 0
    second = EC.load(seeded)
    assert (second["run"]["inserted"], second["run"]["updated"], second["run"]["invalidated"]) == (0, 0, 0)
    seeded._derived = None
    kb = seeded.load_kb()
    assert kb.structure.programme.id == "BTECH_CHE"
    assert kb.rules.max_credits_per_term == 65


def test_an_admin_edit_survives_a_reload(seeded, db_url):
    EC.load(seeded)
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("UPDATE kb.course SET title = 'Fluids (edited)', origin = 'admin' WHERE code = 'CHE212'")
    out = EC.load(seeded)
    assert out["run"]["conflicts"] == 1
    assert count(db_url, "SELECT count(*) FROM kb.course WHERE code = 'CHE212' AND title = 'Fluids (edited)'") == 1


def test_a_replan_runs_on_the_institute_wide_kb(seeded):
    from recommendation_system.src.service import RecommendationService

    assert EC.load(seeded)["run"]["status"] != "failed"
    seeded._derived = None
    r = RecommendationService(store=seeded).replan("S1024", event="initial", now="2027-02-15T08:00:00+05:30",
                                                   dry_run=True)
    assert r["plan"]["semester_plan"]["solver_status"] == "OPTIMAL"
    # B.Tech Chemical Engineering (the demo student S5002's programme): the record carries its degree total
    record = RecommendationService(store=seeded).get_record("S1024")
    assert record["programme_id"] == "BTECH_CHE" and record["programme_total_credits"] == 394
