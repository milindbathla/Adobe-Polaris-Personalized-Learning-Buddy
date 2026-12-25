"""The course -> skill rubric map (backend/app/ingest/skill_rubric.py, migration 0005)."""
from __future__ import annotations

import json

import psycopg
import pytest

from backend.app.ingest import skill_rubric as R

CFG = json.loads(R.CONFIG.read_text(encoding="utf-8"))
SRC = R.REPO / CFG["file"]
needs_source = pytest.mark.skipif(not SRC.exists(), reason="course -> skill rubric workbook not present")


def count(url: str, sql: str) -> int:
    with psycopg.connect(url) as c:
        return c.execute(sql).fetchone()[0]


@needs_source
def test_the_workbook_parses_into_every_table_without_weights():
    rows, rejects, warnings, summary = R.build(SRC, R.catalogue_codes())
    assert rejects == []
    assert summary["skills"] == 204 and summary["components"] == 816 and summary["records"] == 2356
    assert summary["addon_records"] == 183 and summary["links_by_status"]["provisional"] > 0
    assert summary["links_by_status"]["title_lead"] > 0 and summary["evidence"] > 4000
    # weights are not ingested (D23): no stored column or extra carries one
    for rs in rows.values():
        for r in rs:
            assert not any("weight" in k or "contribution" in k for k in list(r) + list(r["extra"]))
    # an unverified (title) link has no component; every evidence row belongs to a link
    links = rows[R.LINK.table]
    assert all(not l["explicit_components"] for l in links if l["status"] in R.UNVERIFIED)
    keys = {(l["record_id"], l["skill_id"]) for l in links}
    assert all((e["record_id"], e["skill_id"]) in keys for e in rows[R.EVIDENCE.table])
    # status codes we create never carry the institute's name (D27)
    codes = {r[c] for r in rows[R.RECORD.table] for c in ("mapping_status", "description_status")}
    assert not any("iit" in c.lower() for c in codes)


@needs_source
def test_codes_missing_from_the_catalogue_become_stubs_and_slash_lists_stay_pending():
    known = R.catalogue_codes()
    rows, _, warnings, summary = R.build(SRC, known)
    stubs = rows["kb.catalogue_course"]
    assert len(stubs) == summary["catalogue_stubs"] > 200
    assert all(s["code"] not in known and "/" not in s["code"] and s["extra"]["stub"] for s in stubs)
    assert all(s["dept"] == "" and s["content"] == "" and s["credits_total"] is None for s in stubs)
    assert any("ME496/ME497" in w for w in warnings)
    # a stray full stop is cleaned, so "EE490." maps to the catalogue's EE490 and gets no stub
    assert "EE490" in known and not any(s["code"].startswith("EE490") for s in stubs)
    rec = next(r for r in rows[R.RECORD.table] if r["extra"].get("code_as_printed") == "EE490.")
    assert rec["course_code"] == "EE490"


@needs_source
def test_load_is_idempotent(pg, db_url):
    first = R.load_all(pg)
    assert first["rubric"]["status"] in ("done", "done_with_issues") and first["missing"] == []
    assert count(db_url, "SELECT count(*) FROM kb.rubric_skill") == 204
    assert count(db_url, "SELECT count(*) FROM kb.course_rubric_record WHERE mapping_status = 'no_match'") > 0
    second = R.load_all(pg)
    assert (second["rubric"]["inserted"], second["rubric"]["updated"], second["rubric"]["invalidated"]) == (0, 0, 0)
    assert count(db_url, "SELECT count(*) FROM kb.course_rubric_link_history") == 0


@needs_source
def test_dry_run_writes_nothing(pg, db_url):
    out = R.load_all(pg, dry_run=True)
    assert out["rubric"]["inserted"] > 10000
    assert count(db_url, "SELECT count(*) FROM kb.course_rubric_link") == 0


@needs_source
def test_an_unknown_status_rejects_the_row_and_invalidates_nothing(pg, db_url, monkeypatch):
    R.load_all(pg)
    monkeypatch.setattr(R, "DESCRIPTION", {k: v for k, v in R.DESCRIPTION.items() if v != "missing"})
    out = R.load_all(pg)
    assert any("unknown status" in x["reason"] for x in out["rubric"]["rejects"])
    assert out["rubric"]["invalidated"] == 0
    assert count(db_url, "SELECT count(*) FROM kb.course_rubric_record WHERE invalid_at IS NOT NULL") == 0


@needs_source
def test_the_catalogue_load_keeps_stubs_and_adopts_one_it_gains(pg, db_url, tmp_path):
    from backend.app.ingest import courses as C
    C.load_all(pg)
    R.load_all(pg)
    stubs = count(db_url, "SELECT count(*) FROM kb.catalogue_course WHERE source_type = 'open_resource' "
                          "AND invalid_at IS NULL")
    assert stubs > 200
    again = C.load_all(pg)                                   # a full catalogue reload leaves the stubs alone
    assert again["catalogue"]["invalidated"] == 0 and again["catalogue"]["inserted"] == 0
    # a later catalogue that lists a stubbed code takes the row over, and the rubric then stops owning it
    extra = tmp_path / "courses_2027.json"
    extra.write_text(json.dumps({"catalogue_year": "2027", "courses": [
        {"code": "AE642", "catalogue_year": "2027", "title": "SATELLITE ATTITUDE DYNAMICS AND CONTROL"}]}))
    cfg = json.loads(C.CONFIG.read_text(encoding="utf-8"))
    cfg["catalogue"] = cfg["catalogue"] + [str(extra)]
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(cfg))
    C.load_all(pg, config=p)
    assert count(db_url, "SELECT count(*) FROM kb.catalogue_course WHERE code = 'AE642' AND "
                         "source_type = 'institute' AND invalid_at IS NULL") == 1
    out = R.load_all(pg)                                     # no key collision with the adopted row
    assert out["rubric"]["status"] != "failed"
    assert count(db_url, "SELECT count(*) FROM kb.catalogue_course WHERE source_type = 'open_resource' "
                         "AND invalid_at IS NULL") == stubs - 1


def test_a_missing_source_is_reported_not_raised(pg, tmp_path):
    p = tmp_path / "sources.json"
    p.write_text(json.dumps({"file": "xls/nope.xlsx", "source_key": "course_skill_rubric"}))
    assert R.load_all(pg, config=p) == {"missing": ["xls/nope.xlsx"], "summary": {}, "rubric": None}
