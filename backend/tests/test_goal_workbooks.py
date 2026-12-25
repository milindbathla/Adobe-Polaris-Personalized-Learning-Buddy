"""Goal-taxonomy workbooks: parsing, graph rules, mapping rules and the Postgres loader
(docs/assessment_non_course_evidence.md, section 3)."""
from __future__ import annotations

import json
from pathlib import Path

import psycopg
import pytest

from backend.app.ingest import load as L
from backend.app.ingest.graph import GEdge, Graph, ready
from backend.app.ingest.mapping import Rules, goal_merge_targets, map_topic, noncourse_skill_id
from backend.app.ingest.workbooks import TopicRec, parse

ROOT = Path(__file__).resolve().parents[2]
CFG = json.loads((ROOT / "data/seed/goal_workbooks/sources.json").read_text(encoding="utf-8"))
WB_DIR = ROOT / CFG["dir"]
HAVE_WORKBOOKS = all((WB_DIR / f).exists() for f in CFG["sources"])
needs_workbooks = pytest.mark.skipif(not HAVE_WORKBOOKS, reason=f"goal workbooks not present in {WB_DIR}")


def topic(title: str, skill: str = "Some skill", tid: str = "x:G01-T001") -> TopicRec:
    return TopicRec(tid, "x:G01", tid.split(":")[1], title, skill, None, "", "", "", [], 0)


# ---------------------------------------------------------------- graph rules
def test_or_group_takes_the_earliest_option_and_and_groups_take_the_latest():
    # T needs (A or B) and C; A is deep (wave 3), B and C are roots.
    g = Graph(["A0", "A1", "A", "B", "C", "T"], [
        GEdge("A0", "A1", 5, "g0"), GEdge("A1", "A", 5, "g1"),
        GEdge("A", "T", 5, "or"), GEdge("B", "T", 5, "or"), GEdge("C", "T", 5, "and2"),
        GEdge("A1", "T", 4, None)])
    assert g.hard_wave("A") == 3
    assert g.hard_wave("T") == 2                     # B (wave 1) satisfies the OR group; C is wave 1
    assert g.suggested_wave("T") == 4                # longest path over every edge: A0 -> A1 -> A -> T
    assert g.groups["T"] == [["C"], ["A", "B"]] or g.groups["T"] == [["A", "B"], ["C"]]
    assert g.required("T") == frozenset({"C"})       # A and B are alternatives, so neither is on every route
    assert ready(g.groups["T"], {"B", "C"}) and not ready(g.groups["T"], {"A", "B"})


def test_ancestors_rank_by_strength_then_required_then_hops():
    g = Graph(["R", "M", "T", "H"], [GEdge("R", "M", 5, "a"), GEdge("M", "T", 5, "b"), GEdge("H", "T", 3, None)])
    anc = g.ancestors("T")
    assert [a["topic_id"] for a in anc] == ["M", "R", "H"]
    assert anc[1] == {"topic_id": "R", "strength": 5, "hops": 2, "required": True}
    assert anc[2]["strength"] == 3 and not anc[2]["required"]


def test_a_cycle_is_broken_and_reported():
    g = Graph(["A", "B"], [GEdge("A", "B", 5, "x"), GEdge("B", "A", 4, None)])
    assert len(g.cycles) == 1 and g.cycles[0].strength == 4   # the weaker edge goes
    assert g.hard_wave("B") == 2


# ---------------------------------------------------------------- mapping rules
def test_canonical_skill_ids_merge_labels_that_differ_only_in_punctuation():
    assert noncourse_skill_id("Data structures & algorithms") == noncourse_skill_id("Data Structures and Algorithms")
    assert noncourse_skill_id("Resume preparation") != noncourse_skill_id("Interview preparation")
    assert len(noncourse_skill_id("x" * 200)) <= 59


def test_course_links_need_a_kb_skill_and_weights_sum_to_one():
    rules = Rules.load()
    m = map_topic(topic("Probability, inference and optimisation"), rules, {"sk_probability", "sk_optimization"})
    assert [x["skill_id"] for x in m.course_links] == ["sk_probability", "sk_optimization"]
    assert sum(x["weight"] for x in m.course_links) == pytest.approx(1.0) and m.evidence_class == "A"
    m = map_topic(topic("Probability distributions"), rules, {"sk_dsa"})   # sk_probability not in this KB
    assert m.course_links == [] and m.warnings


def test_the_dry_run_false_positives_are_gone():
    rules = Rules.load()
    kb = set(rules.course)
    assert map_topic(topic("Reading, inference and critical reasoning"), rules, kb).course_links == []
    assert map_topic(topic("Quantitative aptitude and efficient numerical reasoning"), rules, kb).course_links == []
    assert map_topic(topic("Regulatory mandates and domain law", "Economics and financial institutions"),
                     rules, kb).course_links == []
    # a very short title falls back to the skill label
    assert [x["skill_id"] for x in map_topic(topic("tries", "Data structures"), rules, kb).course_links] == ["sk_dsa"]


def test_evidence_classes():
    rules = Rules.load()
    ev = lambda title: map_topic(topic(title), rules, set()).evidence_class  # noqa: E731
    assert ev("Selection conversations and technical explanation") == "N"      # interviews are not assessed
    assert ev("CV, purpose writing and recommendation evidence") == "D"
    assert ev("Application execution, funding and enrolment") == "F"
    assert ev("XAT decision making and ethical judgement") == "B"
    assert ev("Chosen test modules, mock strategy and review") == "C"
    assert ev("Kitchen workflow, service and quality control") == "A"


def test_overrides_replace_the_rule_result_and_are_still_checked():
    rules = Rules.load()
    rules.overrides = {"x:G01-T001": {"course_links": [{"skill_id": "sk_dsa", "weight": 2}, {"skill_id": "nope",
                                                                                            "weight": 1}],
                                      "noncourse_skill_id": "nc_custom"}}
    m = map_topic(topic("Anything"), rules, {"sk_dsa"})
    assert m.course_links == [{"skill_id": "sk_dsa", "weight": 1.0}] and m.noncourse_skill_id == "nc_custom"
    assert any("'nope'" in w for w in m.warnings)


def test_goal_merge_targets_are_validated():
    out, warn = goal_merge_targets({"a:G1": "g_software_sde", "a:G2": "survey:upsc", "a:G3": "g_missing",
                                    "a:G4": "survey:nope"}, {"g_software_sde"}, {"upsc"})
    assert out == {"a:G1": "g_software_sde", "a:G2": "survey:upsc", "a:G3": None, "a:G4": None}
    assert len(warn) == 2


# ---------------------------------------------------------------- the real workbooks
@needs_workbooks
def test_every_workbook_parses_with_the_expected_counts_and_waves_match_study_flow():
    expected = {"global": (6, 69, 137), "competitive": (12, 172, 297), "creative": (13, 156, 208),
                "t1": (25, 693, 922), "topic_corr": (9, 183, 168)}
    rules = Rules.load()
    for fname, key in CFG["sources"].items():
        wb = parse(WB_DIR / fname, key)
        assert (len(wb.goals), len(wb.topics), len(wb.edges)) == expected[key], key
        assert wb.warnings == [], key
        _, mappings, warnings = L.build(wb, rules, set(rules.course), {})
        assert not [w for w in warnings if "Study flow" in w or "cycle" in w], key
        assert len(mappings) == len(wb.topics)
    tc = parse(WB_DIR / "Topic_Correlation.xlsm", "topic_corr")
    assert len(tc.references) == 10 and tc.references[0].url.startswith("https://")
    groups = {}
    for e in tc.edges:
        if e.hard_group:
            groups.setdefault((e.target, e.hard_group), []).append(e.prereq)
    assert sum(len(v) > 1 for v in groups.values()) == 18          # the OR groups survive parsing
    g = parse(WB_DIR / "Global_Topic_Correlation_Visual_Graphs.xlsm", "global")
    assert sum(len(t.resources) for t in g.topics) > 200 and all(t.demonstration for t in g.topics)


# ---------------------------------------------------------------- loader on Postgres
def count(url: str, sql: str) -> int:
    with psycopg.connect(url) as c:
        return c.execute(sql).fetchone()[0]


@needs_workbooks
def test_load_is_idempotent_and_writes_every_table(seeded, db_url):
    first = L.load_all(seeded)
    assert first["missing"] == [] and all(r["status"] != "failed" for r in first["workbooks"].values())
    assert count(db_url, "SELECT count(*) FROM kb.workbook_goal") == 65
    assert count(db_url, "SELECT count(*) FROM kb.workbook_topic") == 1273
    assert count(db_url, "SELECT count(*) FROM kb.workbook_edge") == 1732
    assert count(db_url, "SELECT count(*) FROM kb.topic_skill_mapping") == 1273
    assert count(db_url, "SELECT count(*) FROM kb.workbook_topic_graph") == 1273
    assert count(db_url, "SELECT count(*) FROM kb.noncourse_skill") > 400
    # every course link points at a KB skill
    assert count(db_url, """SELECT count(*) FROM kb.topic_skill_mapping m, jsonb_array_elements(m.course_links) l
                            WHERE NOT EXISTS (SELECT 1 FROM kb.skill s WHERE s.id = l->>'skill_id')""") == 0
    assert count(db_url, "SELECT count(*) FROM kb.topic_skill_mapping WHERE course_links <> '[]'") > 100
    assert count(db_url, "SELECT count(*) FROM kb.workbook_goal WHERE merged_into = 'g_software_sde'") == 2
    second = L.load_all(seeded)
    for r in [*second["workbooks"].values(), second["noncourse_skill"]]:
        assert (r["inserted"], r["updated"], r["invalidated"]) == (0, 0, 0), r
    assert count(db_url, "SELECT count(*) FROM kb.workbook_topic_history") == 0


@needs_workbooks
def test_dry_run_writes_nothing(seeded, db_url):
    out = L.load_all(seeded, dry_run=True)
    assert out["workbooks"]["t1"]["inserted"] > 0
    assert count(db_url, "SELECT count(*) FROM kb.workbook_topic") == 0
    assert count(db_url, "SELECT count(*) FROM ingest.ingest_run WHERE dry_run AND entity LIKE 'goal_workbook:%'") == 5


@needs_workbooks
def test_a_topic_missing_from_a_new_version_is_invalidated_not_deleted(seeded, db_url):
    L.load_all(seeded)
    wb = parse(WB_DIR / "Topic_Correlation.xlsm", "topic_corr")
    gone = wb.topics.pop()
    wb.edges = [e for e in wb.edges if gone.id not in (e.prereq, e.target)]
    rules = Rules.load()
    rows, _, _ = L.build(wb, rules, L._kb_ids(seeded, "kb.skill"), {})
    run = L.Run(seeded, "goal_workbook:topic_corr", "test", "x", False, origin="ingest")
    counts = L._write(seeded, rows, run, ("source_key", "topic_corr"), False)
    assert counts.by_table["kb.workbook_topic"]["invalidated"] == 1
    with psycopg.connect(db_url) as c:
        assert c.execute("SELECT invalid_at IS NOT NULL FROM kb.workbook_topic WHERE id = %s",
                         (gone.id,)).fetchone() == (True,)


def test_load_refuses_without_an_engine_kb(pg):
    with pytest.raises(RuntimeError, match="engine KB not loaded"):
        L.load_all(pg)
