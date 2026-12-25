"""The faculty research interest map (backend/app/ingest/research_map.py, migration 0008, DECISIONS D26)."""
from __future__ import annotations

import json

import psycopg
import pytest

from backend.app.ingest import research_map as R
from backend.tests.test_career_exploration import fake_embedder

CFG = json.loads(R.CONFIG.read_text(encoding="utf-8"))
SRC = R.REPO / CFG["file"]
needs_source = pytest.mark.skipif(not SRC.exists(), reason="faculty research interest workbook not present")


def count(url: str, sql: str) -> int:
    with psycopg.connect(url) as c:
        return c.execute(sql).fetchone()[0]


def config_with(tmp_path, **changes) -> "R.Path":
    p = tmp_path / "sources.json"
    p.write_text(json.dumps({**CFG, **changes}), encoding="utf-8")
    return p


def test_keys_and_topics():
    assert R.faculty_key("ABC-0042") == "fac_0042" and R.faculty_key("0042") is None
    assert R.topics("Combustion · Liquid Atomization | CFD") == ["Combustion", "Liquid Atomization", "CFD"]
    assert R._guidance("Check current XYZ affiliation") == "check_affiliation"   # no institute name in the slug


@needs_source
def test_the_workbook_parses_with_the_exclusions():
    tables, rejects, warnings, s = R.build(SRC, CFG)
    assert rejects == [] and warnings == []
    assert (s["units"], s["faculty"], s["interests"]) == (27, 597, 3010)
    assert sum(v for k, v in s["skipped"].items() if k != "interest of a skipped faculty member") == 85
    fac = tables[R.FACULTY.table]
    excluded = {R.APPOINTMENT[a] for a in CFG["exclude_appointments"]}
    assert not any(f["appointment"] in excluded for f in fac) and all(f["research_topics"] for f in fac)
    ids = {f["faculty_id"] for f in fac}
    assert all(i["faculty_id"] in ids for i in tables[R.INTEREST.table])
    # nothing we create carries the institute's name: keys, column names, slugs
    for rows in tables.values():
        for r in rows:
            assert not any("institute" in k.lower() for k in r)
            assert "institute" not in (r.get("faculty_id", "") + r.get("interest_key", "") + r.get("unit_code", "")).lower()
    # the same label can carry different themes for different faculty: theme is per row
    themes: dict[str, set] = {}
    for i in tables[R.INTEREST.table]:
        themes.setdefault(i["interest_key"], set()).add(i["theme"])
    assert any(len(t) > 1 for t in themes.values())


@needs_source
def test_load_is_idempotent_and_records_skips(pg, db_url):
    first = R.load(pg)
    assert first["run"]["status"] == "done" and first["kb_rebuilt"]["partition"] == "research_map"
    assert count(db_url, "SELECT count(*) FROM kb.faculty") == 597
    assert count(db_url, "SELECT count(*) FROM kb.faculty_interest") == 3010
    detail = count(db_url, f"SELECT (detail->'skipped'->>'appointment: Visiting')::int FROM ingest.ingest_run "
                           f"WHERE id = {first['run']['run_id']}")
    assert detail == 55
    second = R.load(pg)
    r = second["run"]
    assert (r["inserted"], r["updated"], r["invalidated"]) == (0, 0, 0) and second["kb_rebuilt"] is None
    assert count(db_url, "SELECT count(*) FROM kb.faculty_history") == 0


@needs_source
def test_coverage_view_matches_the_source_without_exclusions(pg, db_url, tmp_path):
    R.load(pg, config=config_with(tmp_path, exclude_appointments=[], exclude_without_research=False))
    with psycopg.connect(db_url) as c:
        rows = c.execute("SELECT * FROM kb.v_unit_coverage").fetchall()
    assert len(rows) == 27
    # columns: primary, listed, with_research, gaps vs the source's primary, listed, gaps
    for r in rows:
        assert (r[3], r[4], r[6]) == (r[7], r[8], r[9]), r[0]
    msp = next(r for r in rows if r[0] == "MSP")
    assert msp[3] == 0 and msp[4] == 12        # members only through a second listing


@needs_source
def test_an_unknown_appointment_rejects_the_row_and_invalidates_nothing(pg, db_url, monkeypatch):
    R.load(pg)
    monkeypatch.setattr(R, "APPOINTMENT", {k: v for k, v in R.APPOINTMENT.items() if v != "adjunct"})
    r = R.load(pg)["run"]
    assert r["status"] == "done_with_issues" and r["rejected"] >= 6 and r["invalidated"] == 0
    assert count(db_url, "SELECT count(*) FROM kb.faculty WHERE invalid_at IS NULL") == 597


@needs_source
def test_a_reload_after_an_admin_edit_is_a_conflict(pg, db_url):
    R.load(pg)
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("UPDATE kb.faculty SET title = 'edited', origin = 'admin' WHERE faculty_id = 'fac_0001'")
    assert R.load(pg)["run"]["conflicts"] == 1
    assert count(db_url, "SELECT count(*) FROM kb.faculty WHERE title = 'edited'") == 1


@needs_source
def test_embedding_and_search(pg):
    R.load(pg)
    emb = fake_embedder()
    first = R.embed_pending(pg, emb, "fake/bow", batch=500)
    assert first["error"] is None and first["pending"] == 0 and first["embedded"] == 1653 + 597
    assert R.embed_pending(pg, emb, "fake/bow")["embedded"] == 0
    q = "combustion and rocket propulsion"
    vec = R.search(pg, q, embedder=emb, model="fake/bow")
    lex = R.search(pg, q)
    assert vec["method"] == "embedding" and lex["method"] == "lexical"
    for out in (vec, lex):
        top = out["faculty"][0]
        assert top["unit_code"] == "AE" and top["matches"]
    # a unit filter keeps second listings: the photonics programme has no home members
    photonics = R.search(pg, "lasers and photonics", unit="PSEP")
    assert photonics["faculty"] and all(f["unit_code"] != "PSEP" for f in photonics["faculty"])
