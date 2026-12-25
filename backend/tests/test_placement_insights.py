"""placement_insights partition: source parsing, classification rules, the build guards and the Postgres loader
("Placement Insights Ingestion Tables, Schema and Use in the Learning Buddy.md")."""
from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

import psycopg
import pytest

from backend.app.ingest import placement as P

ROOT = Path(__file__).resolve().parents[2]
ANN = json.loads(P.ANNOTATIONS.read_text(encoding="utf-8"))
SOURCE = ROOT / ANN["source"]
needs_source = pytest.mark.skipif(not SOURCE.exists(), reason=f"placement source not present: {SOURCE}")


@pytest.fixture(scope="module")
def built():
    return P.build_rows(SOURCE.read_text(encoding="utf-8"), ANN)


# ---------------------------------------------------------------- parsing and build
def test_sentences_keep_abbreviations_whole():
    assert P.sentences("A D. E. Shaw account asked. J.P. Morgan accounts describe math.") == [
        "A D. E. Shaw account asked.", "J.P. Morgan accounts describe math."]


def test_parse_handles_families_top_level_track_heading_and_paragraph_tracks():
    md = ("# **Title**\n\n1. # **Software Engineering**\n\n# **General software development**\n\n"
          "**Company and role examples** · Amazon SDE.\n\n·        **Build.** One. Two.  \n\n"
          "2. # **Preparation Across Roles**\n\n## **Build evidence**\n\nKeep a résumé. Tailor it.\n\n"
          "**XYZ sources**  I26-005, P26-033\n")
    fams, tracks = P.parse_source(md, ["SWE", "ALL"])
    assert fams == [("SWE", "Software Engineering"), ("ALL", "Preparation Across Roles")]
    assert [t.track_id for t in tracks] == ["SWE-01", "ALL-01"]
    assert tracks[0].example_roles == "Amazon SDE." and tracks[0].bullets == [("Build.", "One. Two.")]
    assert tracks[1].bullets == [("", "Keep a résumé. Tailor it.")]
    assert tracks[1].source_ids == ["I26-005", "P26-033"]


@pytest.mark.parametrize("text,kind,claim", [
    ("Amazon’s reported interview paired graph and sliding-window problems.", "interview_evidence",
     "single_account"),
    ("IMC’s accounts include rapid reasoning.", "interview_evidence", "multiple_accounts"),
    ("A Sai account reports organic synthesis reasoning.", "interview_evidence", "single_account"),   # verb
    ("A MathWorks account described coding in two languages.", "interview_evidence", "single_account"),
    ("Accounts mention résumé shortlisting, mocks and interviews.", "interview_evidence",
     "multiple_accounts"),
    ("In a mock group discussion, state the objective.", "practice_drill", "synthesised_advice"),
    ("For an industrial AI scenario such as the Honeywell account’s prompt, define the intervention.",
     "prep_advice", "synthesised_advice"),
    ("Use Striver A2Z for coverage.", "resource_mention", "synthesised_advice"),
])
def test_wording_rules(text, kind, claim):
    comp = P.Companies(["Amazon", "IMC", "Sai Life Sciences", "MathWorks", "Honeywell"], {"Sai": "Sai Life Sciences"})
    assert P.classify(text, comp.find(text), ["Striver A2Z"]) == (kind, claim)


def test_company_matching_prefers_the_longest_name_and_resolves_aliases():
    comp = P.Companies(["Reliance Industries", "Reliance New Energy", "Siemens", "Siemens Energy"],
                       {"Reliance": "Reliance Industries", "JLR": "Jaguar Land Rover"})
    assert comp.find("Reliance New Energy accounts and a Reliance report") == ["Reliance New Energy",
                                                                               "Reliance Industries"]
    assert comp.find("Siemens Energy HVDC; JLR reports") == ["Siemens Energy", "Jaguar Land Rover"]
    assert comp.find("Citizens of TIMBUKTU") == []


@needs_source
def test_build_matches_the_design_counts(built):
    n = {f: len(r) for f, r in built.items()}
    assert n == {"role_families.csv": 8, "role_tracks.csv": 56, "track_insights.csv": 356, "track_skills.csv": 256,
                 "skill_vocab.csv": 76, "track_round_types.csv": 162, "resources.csv": 17, "sources.csv": 189}
    kinds = {k: sum(r["kind"] == k for r in built["track_insights.csv"]) for k in
             ("interview_evidence", "prep_advice", "practice_drill", "resource_mention")}
    assert kinds["resource_mention"] == 6 and sum(kinds.values()) == 356


@needs_source
def test_design_doc_samples(built):
    ins = {r["insight_id"]: r for r in built["track_insights.csv"]}
    a = ins["SWE-01-003"]
    assert (a["kind"], a["claim_strength"], a["companies"]) == ("interview_evidence", "single_account", ["Amazon"])
    assert a["text"] == "Amazon’s reported interview paired graph and sliding-window problems."
    assert a["source_status"] == "shared_block" and a["source_ids"] == ["P25-100", "P25-101", "P26-063", "P25-072"]
    b = ins["FIN-01-003"]
    assert (b["kind"], b["claim_strength"], b["companies"]) == ("interview_evidence", "multiple_accounts", ["IMC"])
    c = ins["CON-05-005"]
    assert (c["kind"], c["claim_strength"], c["companies"]) == ("practice_drill", "synthesised_advice", [])
    tracks = {t["track_id"]: t for t in built["role_tracks.csv"]}
    assert [t for t in tracks if tracks[t]["source_status"] == "missing"] == ["SWE-05", "SWE-06", "SWE-07", "SWE-08"]
    assert tracks["CORE-04"]["track_name"] == "Aerospace flight systems and mechanical R&D"   # unescaped


@needs_source
def test_every_sentence_is_verbatim_and_nothing_names_the_office(built):
    flat = P.unescape(SOURCE.read_text(encoding="utf-8"))
    assert all(r["text"] in flat for r in built["track_insights.csv"])
    office = "S" + "PO"   # the source's own label for the placement office (CLAUDE.md section 2)
    for f in P.CSVS:
        assert office not in (P.SEED_DIR / f).read_text(encoding="utf-8"), f


@needs_source
def test_committed_csvs_are_current():
    assert P.build(check=True)["stale"] == []


@needs_source
@pytest.mark.parametrize("mutate,message", [
    (lambda a: a["tracks"][0]["core_skills"].append("not_a_tag"), "not in the vocabulary"),
    (lambda a: a["resources"].append({**a["resources"][0], "resource_id": "R99", "match_text": "No Such Book"}),
     "not in the source"),
    (lambda a: a["insight_overrides"].append({"track_id": "SWE-01", "starts_with": "Nothing like this",
                                              "kind": "prep_advice"}), "matches no sentence"),
    (lambda a: a["tracks"].pop(), "is in the source only"),
])
def test_build_refuses_bad_annotations(mutate, message):
    ann = json.loads(json.dumps(ANN))
    mutate(ann)
    with pytest.raises(P.BuildError, match=message):
        P.build_rows(SOURCE.read_text(encoding="utf-8"), ann)


# ---------------------------------------------------------------- loader (Postgres)
def _count(url: str, table: str, live: bool = True) -> int:
    with psycopg.connect(url) as c:
        return c.execute(f"SELECT count(*) FROM {table}" + (" WHERE invalid_at IS NULL" if live else "")).fetchone()[0]


def _copy_seed(tmp_path: Path) -> Path:
    d = tmp_path / "seed"
    shutil.copytree(P.SEED_DIR, d)
    return d


def _rewrite(path: Path, fn) -> None:
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
        cols = list(rows[0])
    rows = [r for r in (fn(r) for r in rows) if r is not None]
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, cols, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def test_load_is_idempotent_and_reports_pending_references(seeded, db_url):
    r1 = P.load(seeded)
    assert r1["status"] == "done_with_issues" and r1["inserted"] == 8 + 56 + 356 + 256 + 76 + 162 + 17 + 189
    assert not [x for x in r1["rejects"] if x["row"] is not None]            # no row rejected
    reasons = [x["reason"] for x in r1["rejects"]]
    assert any(x.startswith("pending_reference: no kb_skill_id") for x in reasons)
    assert sum(x.startswith("quality: no url") for x in reasons) == 17
    assert r1["kb_rebuilt"]["partition"] == "placement_insights"
    r2 = P.load(seeded)
    assert r2["inserted"] == r2["updated"] == r2["invalidated"] == 0 and r2["unchanged"] == r1["inserted"]
    assert r2["kb_rebuilt"] is None
    assert _count(db_url, "kb.placement_track_insight") == 356
    with psycopg.connect(db_url) as c:
        swe = c.execute("SELECT skill_tag, emphasis FROM kb.placement_track_skill WHERE track_id = 'SWE-01' "
                        "ORDER BY emphasis").fetchall()
        assert swe == [("dsa_core", "core"), ("graphs_dp", "supporting")]
        assert c.execute("SELECT source_type, source FROM kb.placement_role_track WHERE track_id = 'SWE-01'"
                         ).fetchone() == ("institute", "placement_cell")
        assert c.execute("SELECT family_name, ord FROM kb.placement_role_family WHERE family_id = 'ALL'"
                         ).fetchone() == ("Preparation Across Roles", 8)


def test_unknown_kb_skill_is_a_warning_not_a_reject(pg, db_url, tmp_path):
    # no engine KB loaded at all: every kb_skill_id and goal profile dangles, and every row still loads
    r = P.load(pg)
    assert r["status"] == "done_with_issues" and not [x for x in r["rejects"] if x["row"] is not None]
    assert any("kb_skill_id sk_dsa is not in kb.skill" in x["reason"] for x in r["rejects"])
    assert any("goal profile g_software_sde" in x["reason"] for x in r["rejects"])
    assert _count(db_url, "kb.placement_skill_vocab") == 76


def test_a_dropped_sentence_is_invalidated_not_deleted(seeded, db_url, tmp_path):
    P.load(seeded)
    d = _copy_seed(tmp_path)
    _rewrite(d / "track_insights.csv", lambda r: None if r["insight_id"] == "SWE-01-003" else r)
    r = P.load(seeded, d)
    # only SWE-01 rows after the dropped one move up; no other track is re-versioned
    assert r["invalidated"] == 1 and r["inserted"] == 0 and r["updated"] == 6     # SWE-01-004 .. -009
    assert _count(db_url, "kb.placement_track_insight") == 355
    assert _count(db_url, "kb.placement_track_insight", live=False) == 356
    with psycopg.connect(db_url) as c:
        assert c.execute("SELECT count(*) FROM kb.placement_track_insight_history").fetchone()[0] == 7
        assert c.execute("SELECT count(*) FROM kb.placement_track_insight_history WHERE track_id <> 'SWE-01'"
                         ).fetchone()[0] == 0


def test_an_admin_edit_survives_a_reingest_as_a_conflict(seeded, db_url):
    P.load(seeded)
    with psycopg.connect(db_url) as c:
        c.execute("UPDATE kb.placement_skill_vocab SET kb_skill_id = 'sk_programming', origin = 'admin' "
                  "WHERE skill_tag = 'sql'")
    r = P.load(seeded)
    assert r["conflicts"] == 1
    with psycopg.connect(db_url) as c:
        assert c.execute("SELECT kb_skill_id FROM kb.placement_skill_vocab WHERE skill_tag = 'sql'"
                         ).fetchone()[0] == "sk_programming"


def test_bad_rows_are_rejected_with_line_numbers(seeded, db_url, tmp_path):
    d = _copy_seed(tmp_path)
    _rewrite(d / "track_round_types.csv",
             lambda r: {**r, "round_type": "speed_dating"} if (r["track_id"], r["round_type"]) ==
             ("SWE-01", "online_assessment") else r)
    _rewrite(d / "track_insights.csv",
             lambda r: {**r, "text": r["text"] + " Edited."} if r["insight_id"] == "SWE-01-004" else r)
    r = P.load(seeded, d)
    bad = {x["key"]: x for x in r["rejects"] if x["row"] is not None}
    assert set(bad) == {"track_round_types.csv", "track_insights.csv"}
    assert bad["track_round_types.csv"]["row"] == 2 and "round_type" in bad["track_round_types.csv"]["reason"]
    assert "text_hash does not match" in bad["track_insights.csv"]["reason"]
    assert _count(db_url, "kb.placement_track_round") == 161


def test_dry_run_writes_nothing(seeded, db_url):
    r = P.load(seeded, dry_run=True)
    assert r["inserted"] > 0
    assert _count(db_url, "kb.placement_role_track") == 0


def test_raw_edit_with_an_invalid_enum_is_refused_by_the_table(seeded, db_url):
    P.load(seeded)
    with pytest.raises(psycopg.errors.CheckViolation):
        with psycopg.connect(db_url) as c:
            c.execute("UPDATE kb.placement_track_insight SET kind = 'gospel' WHERE insight_id = 'SWE-01-003'")
