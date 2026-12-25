"""D30: the recommender's engine KB includes records derived from the goal workbooks (0002), the placement tracks
(0003) and NPTEL lectures linked to topics (0011 + 0012). recommendation_system/src/kb_sources.py."""
from __future__ import annotations

import psycopg
import pytest

from backend.app.ingest import load as W
from backend.app.ingest import nptel_topics as NT
from backend.app.ingest import placement as P
from recommendation_system.src.graph import JSONGraphLoader
from recommendation_system.src.pg_store import PgStore
from recommendation_system.src.service import RecommendationService

NOW = "2027-02-15T08:00:00+05:30"


def sql(url: str, q: str, args=()):
    with psycopg.connect(url, autocommit=True) as c:
        cur = c.execute(q, args)
        return cur.fetchall() if cur.description else None


@pytest.fixture
def partitions(seeded):
    """The engine KB and students, plus the goal workbook and placement partitions as make reset loads them."""
    W.load_all(seeded)
    P.load(seeded)
    return seeded


def test_workbook_goals_and_tracks_become_engine_goals(partitions):
    kb = partitions.load_kb()
    JSONGraphLoader().load(kb, strict=True)  # every derived reference resolves: no integrity error
    rep = kb.sources
    assert rep["workbook_goals"]["goals"] > 40 and rep["workbook_goals"]["topics"] > 1000
    assert rep["workbook_goals"]["pending_references"] == 0
    goals = {g.id: g for g in kb.competency.goal_profiles}
    # a merge group with a survey code and no engine profile becomes that survey goal's profile
    upsc = goals["survey:upsc"]
    assert set(upsc.workbook_goal_ids) == {"competitive:01", "competitive:02", "t1:G19"}
    assert any(r.essential for r in upsc.requirements)
    assert all(r.skill_id.startswith(("nc_", "sk_")) for r in upsc.requirements)
    # a workbook goal merged into an engine goal leaves the curated engine profile as it is
    assert "t1:G01" not in goals and goals["g_software_sde"].requirements == \
        [g for g in partitions.load_kb().competency.goal_profiles if g.id == "g_software_sde"][0].requirements
    assert not getattr(goals["g_software_sde"], "kb_source", None)
    # placement tracks with no engine goal become goals over the sk_* skills their vocabulary maps to
    tracks = [g for g in goals.values() if g.id.startswith("track:")]
    assert tracks and all(r.skill_id.startswith("sk_") for g in tracks for r in g.requirements)
    assert rep["placement_tracks"]["covered_by_engine_goal"] >= 1  # SWE-01 -> g_software_sde
    # topics: hard (strength 5) workbook edges are prerequisites; resources keep the workbook's url and note
    topics = {t.id: t for t in kb.competency.topics}
    assert rep["workbook_goals"]["prereq_edges"] > 0
    assert any(t.prereq_topics for t in topics.values() if getattr(t, "kb_source", None))
    res = [r for r in kb.content.resources if getattr(r, "kb_source", None) == "workbook_goals"]
    assert res and all(r.covers and r.covers[0].topic_id in topics for r in res)
    assert {r.format for r in res} <= {"VIDEO", "READING", "LECTURE"}
    assert "coverage" in rep and set(rep["coverage"]["goals"]) >= {"survey:upsc"}


def test_write_kb_never_copies_derived_records_into_engine_tables(partitions):
    kb = partitions.load_kb()
    assert any(s.id.startswith("nc_") for s in kb.competency.skills)
    counts = partitions.write_kb(kb)
    assert counts.changed == 0 and counts.conflicts == 0
    assert sql(partitions.conninfo, "SELECT count(*) FROM kb.skill WHERE starts_with(id, 'nc_')")[0][0] == 0
    assert sql(partitions.conninfo, "SELECT count(*) FROM kb.goal_profile WHERE starts_with(id, 'survey:')")[0][0] == 0


def test_derived_records_follow_source_edits(partitions):
    url = partitions.conninfo
    tid = sql(url, "SELECT id FROM kb.workbook_topic WHERE goal_id = 'competitive:01' ORDER BY id LIMIT 1")[0][0]
    before = {t.id: t.title for t in partitions.load_kb().competency.topics}[tid]
    sql(url, "UPDATE kb.workbook_topic SET title = 'Edited by an admin', origin = 'admin' WHERE id = %s", (tid,))
    after = {t.id: t.title for t in partitions.load_kb().competency.topics}[tid]  # cache keyed on the source rows
    assert before != after == "Edited by an admin"
    sql(url, "UPDATE kb.workbook_goal SET invalid_at = now() WHERE id IN ('competitive:01', 'competitive:02', "
             "'t1:G19')")
    assert "survey:upsc" not in {g.id for g in partitions.load_kb().competency.goal_profiles}


def test_sources_can_be_switched_off(partitions, monkeypatch):
    from recommendation_system.src import kb_sources as KS

    cfg = {k: {**v, "enabled": False} if isinstance(v, dict) else v for k, v in KS.settings().items()}
    monkeypatch.setattr(KS, "settings", lambda: cfg)
    kb = PgStore(partitions.conninfo).load_kb()
    assert not any(getattr(x, "kb_source", None) for x in kb.competency.goal_profiles + kb.competency.topics)


def _nptel(url: str) -> None:
    sql(url, "INSERT INTO kb.nptel_course (course_id, id_kind, title, department, total_lectures) "
             "VALUES ('900000001', 'nptel', 'Probability Foundations', 'MTH', 3)")
    for n, dur in ((1, 1500), (2, None), (3, 1200)):
        sql(url, "INSERT INTO kb.nptel_lecture (course_id, lecture_number, title, video_url, link_kind, duration_s, "
                 "summary_quality) VALUES ('900000001', %s, %s, 'https://example.invalid/v', 'video', %s, 'ok')",
            (n, f"Lecture title {n}", dur))
    # scores relative to the configured floor, so the rule (at / above min_score used, below stored but unused) is
    # tested whatever embedding model the thresholds are calibrated for (they moved from nomic to OpenAI, D61)
    from recommendation_system.src.kb_sources import settings
    m = float(settings()["nptel_lectures"]["min_score"])
    rows = [(1, "t_probability", m + 0.08, 1), (2, "t_probability", m + 0.02, 2),   # kept
            (3, "t_probability", m - 0.07, 3),                                      # below min_score: stored, not used
            (3, "t_gone_topic", min(0.99, m + 0.12), 1)]                            # pending reference: dropped
    for n, t, s, r in rows:
        sql(url, "INSERT INTO kb.nptel_topic_link (course_id, lecture_number, topic_id, score, rank, model) "
                 "VALUES ('900000001', %s, %s, %s, %s, 'test-model')", (n, t, s, r))


def test_linked_nptel_lectures_become_media_resources(seeded):
    _nptel(seeded.conninfo)
    kb = seeded.load_kb()
    JSONGraphLoader().load(kb, strict=True)
    lec = {r.id: r for r in kb.content.resources if r.id.startswith("nptel:")}
    assert set(lec) == {"nptel:900000001#1", "nptel:900000001#2"}
    one = lec["nptel:900000001#1"]
    assert one.format == "VIDEO" and one.duration_min == 25 and [c.topic_id for c in one.covers] == ["t_probability"]
    assert one.title == "Probability Foundations (NPTEL), lecture 1: Lecture title 1"
    assert lec["nptel:900000001#2"].duration_min == 30  # unreadable duration: the configured default
    assert kb.sources["nptel_lectures"]["pending_references"] == 1


def test_replan_towards_a_survey_goal_uses_its_workbook_skills(partitions):
    svc = RecommendationService(store=partitions.overlay())
    svc.switch_goal("S1024", "survey:upsc", "G9", "2030-06-30", now=NOW)
    gaps = svc.get_gaps("S1024")
    skills = {g["skill_id"] for g in gaps["gaps"]} if "gaps" in gaps else set(map(str, gaps))
    assert any(s.startswith("nc_") for s in skills)
    plan = svc.replan("S1024", "initial", now=NOW)["plan"]
    assert plan["active_goal_refs"] == ["survey:upsc"]


def test_linker_ranks_each_topics_best_lectures():
    tv = [[1.0, 0.0], [0.0, 1.0]]
    lv = [[0.9, 0.1], [0.6, 0.8], [0.1, 0.9], [-1.0, 0.0]]
    keys = [("c", 1), ("c", 2), ("c", 3), ("c", 4)]
    rows = NT.link(["a", "b"], tv, keys, lv, floor=0.5, top=2)
    assert [(r[1], r[2], r[4]) for r in rows] == [(1, "a", 1), (2, "a", 2), (3, "b", 1), (2, "b", 2)]
    assert all(r[3] >= 0.5 for r in rows)
    assert NT.link([], tv, keys, lv, floor=0.5, top=2) == []


def test_linker_skips_without_vectors_and_is_idempotent(db_url):
    assert NT.build(db_url)["status"] == "skipped"


# ---------------------------------------------------------------- pre-approved MOOC / NPTEL list (D32)
def test_approved_list_parses_every_row_and_keeps_repeats_as_warnings():
    import json

    from backend.app.ingest import nptel_approved as NA

    cfg = json.loads(NA.CONFIG.read_text(encoding="utf-8"))
    path = NA.REPO / cfg["file"]
    if not path.exists():
        pytest.skip("source PDF not present")
    rows = NA.read_rows(path)
    table, warnings, summary = NA.build(rows, cfg, catalogue={})
    assert summary["rows"] == 219 and summary["missing_row_numbers"] == []  # incl. row 170 (no space before 30/12)
    assert summary["courses"] == 211 and summary["cross_listed"] == 3
    by = {(r["course_id"], r["dept"]): r for r in table}
    assert by[("104106107", "CHM")]["extra"]["alt_titles"] == ["Chemical Principles II"]
    assert by[("103103209", "CHE")]["title"].startswith("Aspen Plus(R) Simulation")
    assert by[("104101099", "CHM")]["title"].endswith("Physical Chemist's perspective")
    assert all(r["credits"] == 9 and r["slot_type"] == "OE" for r in table)
    assert sum("repeated" in w["reason"] for w in warnings) == 5
    assert sum("pending_reference" in w["reason"] for w in warnings) == 214  # one per listing; kept, not rejected


def test_course_topics_needs_two_lectures_or_a_close_course_vector():
    cfg = {"build_lecture_floor": 0.8, "build_min_lectures": 2, "build_course_floor": 0.7, "build_course_top": 1}
    tv = [[1.0, 0.0], [0.0, 1.0]]
    lectures = {"A": [[1.0, 0.05], [0.98, 0.1], [0.0, 1.0]],   # two lectures on topic a, one on b
                "B": [[0.0, 1.0]]}
    courses = {"B": [0.1, 1.0]}                                  # course B's own vector is close to b
    rows = {(r[0], r[1]): r for r in NT.course_topics(["a", "b"], tv, lectures, courses, cfg)}
    assert set(rows) == {("A", "a"), ("B", "b")}
    assert rows[("A", "a")][2] == 2 and rows[("A", "a")][5] == "lectures"
    assert rows[("B", "b")][5] == "course"


def test_approved_courses_become_credit_eligible_open_courses(seeded):
    url = seeded.conninfo
    _nptel(url)
    sql(url, "INSERT INTO kb.nptel_approved_course (course_id, dept, title, hours, weeks, credits, slot_type, "
             "list_name) VALUES ('900000001', 'MTH', 'Probability Foundations', 30, 12, 9, 'OE', 'test list'), "
             "('900000001', 'CSE', 'Probability Foundations', 30, 12, 9, 'OE', 'test list'), "
             "('900000002', 'CHM', 'Teaches nothing we model', 30, 12, 9, 'OE', 'test list')")
    sql(url, "INSERT INTO kb.nptel_course_topic (course_id, topic_id, lectures, best_score, course_score, method, "
             "model) VALUES ('900000001', 't_probability', 2, 0.86, 0.75, 'both', 'test-model'), "
             "('900000001', 't_gone_topic', 2, 0.9, 0.8, 'both', 'test-model')")
    kb = seeded.load_kb()
    JSONGraphLoader().load(kb, strict=True)
    rep = kb.sources["nptel_approved_courses"]
    assert rep == {"courses": 1, "approved": 2, "no_covered_topic": 1, "pending_references": 1}
    r = {x.id: x for x in kb.content.resources}["nptel_course:900000001"]
    factor = kb.rules.rulebook.credit_unit_factor
    assert r.format == "COURSE" and r.credit_eligible and r.credits == max(1, round(9 / factor))
    assert r.institute_credits == 9 and r.slot_type == "OE" and sorted(r.approved_depts) == ["CSE", "MTH"]
    assert [c.topic_id for c in r.covers] == ["t_probability"] and r.duration_min == 30 * 60
    # the solver may place it as an OE substitute (credit transfer) for a student with a probability gap
    svc = RecommendationService(store=seeded.overlay())
    plan = svc.replan("S1024", "initial", now=NOW)["plan"]
    opens = [o for t in plan["semester_plan"]["terms"] for o in t["open_courses"]]
    assert all(o["credit_transfer"] for o in opens if o["resource_id"].startswith("nptel_course:"))


def test_a_minors_own_courses_become_placeable_open_electives(seeded):
    """Journey P11: a Minor lists courses the engine KB does not have; they become engine courses (open electives
    from semester 5) with a topic teaching the course's mapped sk_* skills, so the planner can place them."""
    url = seeded.conninfo
    sql(url, "INSERT INTO kb.minor (minor_id, title, parse_status) VALUES ('test_minor', 'Test Minor', 'ok')")
    sql(url, "INSERT INTO kb.minor_course (minor_id, group_no, slot_no, option_no, course_code, reference_status) "
             "VALUES ('test_minor', 1, 1, 1, 'CS9901', 'resolved'), ('test_minor', 1, 2, 1, 'CHE211', 'resolved'), "
             "('test_minor', 1, 3, 1, 'CS9902', 'resolved')")
    sql(url, "INSERT INTO kb.catalogue_course (code, catalogue_year, in_current_catalogue, dept, title, "
             "credits_total) VALUES ('CS9901', '2026', true, 'CSE', 'Data Structures Test', 9)")
    sql(url, "INSERT INTO kb.offering (term, code, term_alias, parity, half) VALUES "
             "('2026-27-II', 'CS9901', '2027-EVEN', 'EVEN', 'full')")
    sql(url, "INSERT INTO kb.course_skill (id, name) VALUES ('cs_test_ds', 'Test DS')")
    sql(url, "INSERT INTO kb.course_skill_mapping (course_code, skill_id, weight) VALUES "
             "('CS9901', 'sk_dsa', 0.6), ('CS9901', 'cs_test_ds', 0.9)")
    sql(url, "INSERT INTO kb.catalogue_prereq (id, course_code, prereq_code, strength) VALUES "
             "('CS9901<-ESC9999', 'CS9901', 'ESC9999', 5)")
    kb = seeded.load_kb()
    JSONGraphLoader().load(kb, strict=True)
    rep = kb.sources["minor_courses"]
    # CHE211 is already an engine course; CS9902 has no catalogue row; the ESC9999 prerequisite is not ingested
    assert rep["listed"] == 3 and rep["already_engine"] == 1 and rep["courses"] == 1
    assert rep["no_catalogue_row"] == 1 and rep["pending_prereqs"] == 1
    c = {x.code: x for x in kb.structure.courses}["CS9901"]
    assert c.type == "OE" and c.offered_in == ["EVEN"] and c.prereq_expr is None and c.earliest_semester == 5
    assert c.minor_ids == ["test_minor"] and c.credits == max(1, round(9 / kb.rules.rulebook.credit_unit_factor))
    t = {x.id: x for x in kb.competency.topics}["minor:CS9901"]
    assert [x.skill_id for x in t.teaches][0] == "sk_dsa"  # engine skills first, the course's own label after
    assert seeded.write_kb(kb, dry_run=True).inserted == 0  # never written back into kb.course
