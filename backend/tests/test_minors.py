"""Active Minors -> kb.minor / kb.minor_group / kb.minor_course (backend/app/ingest/minors.py, migration 0018, D42).

The helper tests need no file. The parse and database tests use the real workbook in xls/minors (skipped when
absent)."""
from __future__ import annotations

import json

import psycopg
import pytest

from backend.app.ingest import minors as M
from backend.app.ingest.xlsx import read_workbook

CFG = json.loads(M.CONFIG.read_text(encoding="utf-8"))
SRC = M.REPO / CFG["file"]
needs_source = pytest.mark.skipif(not SRC.exists(), reason="minors workbook not present")


def count(url: str, sql: str) -> int:
    with psycopg.connect(url) as c:
        return c.execute(sql).fetchone()[0]


# ---------------------------------------------------------------- pure helpers
def test_titles_are_cleaned_only():
    assert M.clean_title("AEROSPACE ENGINEEIRNG", CFG) == "Aerospace Engineering"
    assert M.clean_title("MANURACTURING SCIENCES", CFG) == "Manufacturing Sciences"
    assert M.clean_title("MACHINE LEARNING & APPLICATIONS %", CFG) == "Machine Learning & Applications"
    assert M.clean_title("PHYSICAL CHEMISTRY*", CFG) == "Physical Chemistry"
    assert M.clean_title("RF & PHOTONICS", CFG) == "RF & Photonics"
    assert M.clean_title("MICROELECTRONICS/ DIGITAL SYSTEMS", CFG) == "Microelectronics / Digital Systems"


def test_credit_and_batch_text():
    assert M.credits("32-34") == (32, 34)
    assert M.credits("31/33") == (31, 33)
    assert M.credits("1) For each Minor stream, the minimum total credit requirement is 30.") == (30, 30)
    assert M.credits("Minimum 38-44 credits") == (38, 44)
    assert M.credits("") == (None, None)
    assert M.batches("New UGARC (Y22 and later)") == (2022, None)
    assert M.batches("Till Y25 Batch") == (None, 2025)
    assert M.batches("Y26 Batch and onward") == (2026, None)


def test_block_headers():
    assert M.header("COMPULSORY COURSE(S):") == {"kind": "compulsory"}
    assert M.header("Any THREE from:") == {"kind": "choose_n", "n_required": 3}
    assert M.header("and, ONE courses from following list:") == {"kind": "choose_n", "n_required": 1}
    assert M.header("And minimum Two Department Elective Courses") == {"kind": "choose_n", "n_required": 2}
    assert M.header("27 credits worth of courses from Elective courses") == {"kind": "choose_credits",
                                                                            "credits_required": 27}
    assert M.header("At most one of the following courses if taken as PG-DE:**") == {"kind": "cap", "n_max": 1}
    assert M.header("CS345A [09]") is None and M.header("DE PG-1") is None


def test_alternatives_split_outside_parentheses_and_codes_resolve():
    assert M.split_options("CS210A [12/ ESO207A [12]") == ["CS210A [12", "ESO207A [12]"]
    assert M.split_options("ME664A [09] (Prerequisite TA202A, ESO204A or Equivalent)") == [
        "ME664A [09] (Prerequisite TA202A, ESO204A or Equivalent)"]
    known = {"CS345", "EE200A"}
    assert M.resolve("CS345A", known) == ("CS345", "resolved")      # old 'A' suffix dropped
    assert M.resolve("EE200A", known) == ("EE200A", "resolved")     # an exact match wins
    assert M.resolve("ENG 752", known) == ("ENG752", "pending_reference")
    o = M.option("ME661A [09] (Prerequisite TA202A)", {"ME661"})
    assert (o["course_code"], o["credits_as_listed"], o["note"]) == ("ME661", 9, "(Prerequisite TA202A)")
    assert M.option("DE PG-1", set())["reference_status"] == "placeholder"


# ---------------------------------------------------------------- the real workbook
def _build(known=frozenset()):
    sheet = next(iter(read_workbook(SRC).values()))
    return M.build(CFG["file"], sheet, CFG, set(known))


@needs_source
def test_only_active_minors_parse_and_nothing_needs_review():
    b = _build()
    assert b["rejects"] == []
    assert b["summary"]["minors"] == 34 and b["summary"]["needs_review"] == 0
    assert {s["reason"] for s in b["skipped"]} == {"discontinued (remark)",
                                                    "restricted: only for students graduating till 2017"}
    assert len(b["skipped"]) == 4
    ids = {m["minor_id"] for m in b["rows"]["kb.minor"]}
    assert "cse_artificial_intelligence" not in ids and "ce_infrastructure_engineering_and_management" not in ids
    # two batch versions of one Minor get their own ids
    assert {"sds_statistics_and_data_science_to_y25", "sds_statistics_and_data_science_from_y26"} <= ids
    titles = {m["title"] for m in b["rows"]["kb.minor"]}
    assert "Aerospace Engineering" in titles and not any("*" in t or "%" in t for t in titles)


@needs_source
def test_requirement_structure():
    b = _build()
    groups = {(g["minor_id"], g["group_no"]): g for g in b["rows"]["kb.minor_group"]}
    courses = b["rows"]["kb.minor_course"]
    assert groups[("cse_algorithms", 1)]["kind"] == "compulsory"
    assert groups[("cse_algorithms", 2)]["kind"] == "choose_n" and groups[("cse_algorithms", 2)]["n_required"] == 1
    slot1 = [c["code_as_printed"] for c in courses if (c["minor_id"], c["group_no"], c["slot_no"]) ==
             ("cse_algorithms", 1, 1)]
    assert slot1 == ["CS210A", "ESO207A"]                            # one slot, two alternatives
    assert groups[("see_sustainable_energy_engineering", 3)]["kind"] == "cap"
    assert groups[("spase_space_science", 2)]["credits_required"] == 27
    assert groups[("spase_ae_space_technology", 1)]["kind"] == "choose_credits"
    assert groups[("hss_philosophy", 1)]["kind"] == "choose_credits"
    ime = [c for c in courses if c["minor_id"] == "ime_industrial_and_management_engineering"]
    assert [c["reference_status"] for c in ime] == ["placeholder"] * 3


# ---------------------------------------------------------------- database
@needs_source
def test_load_is_idempotent_and_dry_run_writes_nothing(pg, db_url):
    dry = M.load(pg, dry_run=True)
    assert dry["run"]["inserted"] > 300 and count(db_url, "SELECT count(*) FROM kb.minor") == 0
    first = M.load(pg)
    assert first["run"]["status"] == "done" and first["missing"] == []
    assert count(db_url, "SELECT count(*) FROM kb.minor WHERE invalid_at IS NULL") == 34
    second = M.load(pg)
    assert (second["run"]["inserted"], second["run"]["updated"], second["run"]["invalidated"]) == (0, 0, 0)
    assert count(db_url, "SELECT count(*) FROM kb.minor_course_history") == 0
    detail = count(db_url, "SELECT jsonb_array_length(detail->'skipped') FROM ingest.ingest_run "
                           f"WHERE id = {second['run']['run_id']}")
    assert detail == 4


@needs_source
def test_a_minor_dropped_later_is_invalidated_and_an_admin_edit_is_kept(pg, db_url, tmp_path):
    M.load(pg)
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("UPDATE kb.minor SET title = 'Algorithms (edited)', origin = 'admin' "
                  "WHERE minor_id = 'cse_algorithms'")
    cfg = dict(CFG, skip=CFG["skip"] + [{"dept": "PHY", "title": "Gravity", "reason": "test"}])
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(cfg))
    out = M.load(pg, config=p)
    # gravity's minor, groups and courses are invalidated; the admin-edited title is a conflict, left alone
    assert out["run"]["invalidated"] >= 1 and out["run"]["conflicts"] == 1
    assert count(db_url, "SELECT count(*) FROM kb.minor WHERE minor_id = 'phy_gravity' "
                         "AND invalid_at IS NOT NULL") == 1
    assert count(db_url, "SELECT count(*) FROM kb.minor WHERE title = 'Algorithms (edited)'") == 1
    again = M.load(pg)        # back to the normal config: gravity returns, the admin's title still wins
    assert again["run"]["conflicts"] == 1
    assert count(db_url, "SELECT count(*) FROM kb.minor WHERE minor_id = 'phy_gravity' AND invalid_at IS NULL") == 1
    assert count(db_url, "SELECT count(*) FROM kb.minor WHERE title = 'Algorithms (edited)'") == 1


def test_a_missing_source_is_reported_not_raised(pg, tmp_path):
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(dict(CFG, file="xls/minors/nope.xlsx")))
    out = M.load(pg, config=p)
    assert out["missing"] == ["xls/minors/nope.xlsx"] and out["run"] is None
