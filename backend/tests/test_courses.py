"""Course catalogue and the central course -> skill map (backend/app/ingest/courses.py, migration 0004)."""
from __future__ import annotations

import json
from pathlib import Path

import psycopg
import pytest

from backend.app.ingest import courses as C

ROOT = Path(__file__).resolve().parents[2]
CFG = json.loads(C.CONFIG.read_text(encoding="utf-8"))
HAVE_SOURCES = all((ROOT / p).exists() for p in CFG["catalogue"]) and \
    all((ROOT / CFG["dir"] / f).exists() for f in CFG["sources"])
needs_sources = pytest.mark.skipif(not HAVE_SOURCES, reason="catalogue or course workbooks not present")


def rules(**kw) -> C.SkillRules:
    base = dict(engine={"sk_dsa": "Data Structures & Algorithms", "sk_probability": "Probability & Statistics"},
                drop={C._norm("Route and study planning")}, kb_links={C._norm("Statistical inference"): "sk_probability"},
                merges={C._norm("Networking foundations"): "Networking"}, min_score=50)
    base.update(kw)
    return C.SkillRules(**base)


def wb(rows, prereqs=()) -> C.CourseWorkbook:
    return C.CourseWorkbook("k", Path("k.xlsx"), [("G1", "Goal")], [C.SkillRow(*r) for r in rows],
                            [C.Prereq(*p) for p in prereqs])


CAT = [{"code": "CS1"}, {"code": "CS2"}, {"code": "MTH1"}]


# ---------------------------------------------------------------- label rules (Problems A, B, C)
def test_labels_resolve_by_heading_merge_engine_link_and_normalisation():
    r = rules()
    assert r.resolve("Route and study planning") == (None, "planning heading (problem_a.json)")
    assert r.resolve("  ") == (None, "blank label")
    assert r.resolve("Statistical inference") == ("sk_probability", "Probability & Statistics")
    assert r.resolve("Networking foundations") == ("cs_networking", "Networking")
    assert r.resolve("Networking")[0] == "cs_networking"                       # the merge target itself
    assert r.resolve("Data & privacy")[0] == r.resolve("data and Privacy")[0]   # equal after normalisation
    assert len(C.course_skill_id("x" * 200)) <= 59


def test_mapping_keeps_the_best_score_per_course_and_skill_and_weights_sum_to_one():
    w = wb([("G1", "CS1", "Networking foundations", 60, 6), ("G2", "CS1", "Networking", 80, 7),
            ("G1", "CS1", "Statistical inference", 40, 8),                      # below min_match_score
            ("G1", "CS1", "Route and study planning", 90, 9),                   # a heading: not a skill
            ("G1", "", "Statistical inference", 0, 10),                         # placeholder: no course
            ("G1", "CS1", "Data structures", 20 + 50, 11)])
    rows, warnings, summary = C.build(CAT, [w], rules())
    m = {(r["course_code"], r["skill_id"]): r["weight"] for r in rows[C.MAPPING.table]}
    assert m == {("CS1", "cs_networking"): pytest.approx(80 / 150, abs=1e-4),
                 ("CS1", "cs_data_structures"): pytest.approx(70 / 150, abs=1e-4)}
    assert summary["rows_below_min_score"] == 1 and summary["placeholder_rows"] == 1
    skills = {r["id"]: r for r in rows[C.SKILL.table]}
    assert skills["cs_networking"]["aliases"] == ["Networking", "Networking foundations"]
    assert "sk_dsa" in skills and skills["sk_probability"]["aliases"] == ["Statistical inference"]
    assert not warnings


def test_courses_outside_the_catalogue_are_stored_and_reported_as_pending():
    rows, warnings, _ = C.build(CAT, [wb([("G1", "XX9", "Networking", 70, 6)],
                                        [("CS2", "XX8", 5, "AND:XX8", "( XX8 )", "G1")])], rules())
    assert [r["course_code"] for r in rows[C.MAPPING.table]] == ["XX9"]
    assert [r["id"] for r in rows[C.PREREQ.table]] == ["CS2<-XX8"]
    assert sum("pending_reference" in w for w in warnings) == 2


def test_prerequisites_are_deduplicated_across_goals_and_the_strongest_wins():
    w = wb([], [("CS2", "CS1", 3, None, "( CS1 AND MTH1 )", "G1"), ("CS2", "CS1", 5, "OR:( CS1 OR MTH1 )", "x", "G2"),
                ("CS2", "MTH1", 5, "OR:( CS1 OR MTH1 )", "x", "G2")])
    rows, _, _ = C.build(CAT, [w], rules())
    p = {r["id"]: r for r in rows[C.PREREQ.table]}
    assert set(p) == {"CS2<-CS1", "CS2<-MTH1"}
    assert p["CS2<-CS1"]["strength"] == 5 and p["CS2<-CS1"]["hard_group"] == p["CS2<-MTH1"]["hard_group"]


def test_the_latest_catalogue_year_wins(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps({"catalogue_year": "2025", "courses": [
        {"code": "X1", "catalogue_year": "2025", "title": "Old"}, {"code": "X2", "catalogue_year": "2025", "title": "Gone"}]}))
    b.write_text(json.dumps({"catalogue_year": "2026", "courses": [
        {"code": "X1", "catalogue_year": "2026", "title": "New", "credits": {"C": 9.0}}]}))
    rows = {r["code"]: r for r in C.read_catalogue([a, b], "2026")}
    assert rows["X1"]["title"] == "New" and rows["X1"]["years"] == ["2025", "2026"] and rows["X1"]["credits_total"] == 9.0
    assert rows["X2"]["catalogue_year"] == "2025" and rows["X2"]["in_current_catalogue"] is False


# ---------------------------------------------------------------- the real sources
@needs_sources
def test_every_course_workbook_parses():
    total = 0
    for fname, key in CFG["sources"].items():
        w = C.parse_workbook(ROOT / CFG["dir"] / fname, key)
        assert w.goals and w.rows and w.prereqs and not w.warnings, key
        total += len(w.goals)
    assert total == 126


@needs_sources
def test_problem_a_and_the_rules_only_name_labels_that_exist():
    labels = {C._norm(r.label) for f, k in CFG["sources"].items()
              for r in C.parse_workbook(ROOT / CFG["dir"] / f, k).rows}
    r = C.SkillRules.load(CFG)
    assert r.drop <= labels
    assert set(r.kb_links) <= labels and set(r.kb_links.values()) <= set(r.engine)
    assert set(r.merges) <= labels


# ---------------------------------------------------------------- loader on Postgres
def count(url: str, sql: str) -> int:
    with psycopg.connect(url) as c:
        return c.execute(sql).fetchone()[0]


@needs_sources
def test_load_is_idempotent_and_writes_every_table(pg, db_url):
    first = C.load_all(pg)
    assert first["missing"] == [] and first["catalogue"]["status"] == "done"
    assert count(db_url, "SELECT count(*) FROM kb.catalogue_course") == 2136
    assert count(db_url, "SELECT count(*) FROM kb.catalogue_course WHERE NOT in_current_catalogue") == 2
    assert count(db_url, "SELECT count(*) FROM kb.course_workbook") == 6
    assert count(db_url, "SELECT count(*) FROM kb.course_skill WHERE id LIKE 'sk_%'") == 28
    assert count(db_url, "SELECT count(DISTINCT course_code) FROM kb.course_skill_mapping") > 1000
    assert count(db_url, "SELECT count(*) FROM kb.catalogue_prereq") > 50
    # no planning heading became a skill
    assert count(db_url, "SELECT count(*) FROM kb.course_skill WHERE name = 'Conditional branch subjects'") == 0
    assert count(db_url, """SELECT count(*) FROM (SELECT course_code FROM kb.course_skill_mapping GROUP BY 1
                            HAVING abs(sum(weight) - 1) > 0.001) x""") == 0
    second = C.load_all(pg)
    for r in (second["catalogue"], second["course_workbooks"]):
        assert (r["inserted"], r["updated"], r["invalidated"]) == (0, 0, 0), r
    assert count(db_url, "SELECT count(*) FROM kb.course_skill_mapping_history") == 0


@needs_sources
def test_dry_run_writes_nothing(pg, db_url):
    out = C.load_all(pg, dry_run=True)
    assert out["catalogue"]["inserted"] == 2136
    assert count(db_url, "SELECT count(*) FROM kb.catalogue_course") == 0
    assert count(db_url, "SELECT count(*) FROM ingest.ingest_run WHERE dry_run AND entity IN "
                         "('catalogue', 'course_workbooks')") == 2


@needs_sources
def test_a_raised_threshold_invalidates_mappings_instead_of_deleting_them(pg, db_url, tmp_path):
    C.load_all(pg)
    before = count(db_url, "SELECT count(*) FROM kb.course_skill_mapping")
    cfg = dict(CFG, min_match_score=65)
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(cfg))
    out = C.load_all(pg, config=p)
    assert out["course_workbooks"]["invalidated"] > 0
    assert count(db_url, "SELECT count(*) FROM kb.course_skill_mapping") == before      # rows stay, invalid_at set
    assert count(db_url, "SELECT count(*) FROM kb.course_skill_mapping WHERE invalid_at IS NOT NULL") > 0
