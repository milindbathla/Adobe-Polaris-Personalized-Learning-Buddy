"""Department question sheets -> kb.source_question (backend/app/ingest/source_questions.py, migration 0015, D34).

The pure tests parse the real sheets in xls/question_bank (skipped when absent). The database tests load small
hand-made workbooks written here with the standard library, plus one end-to-end load of the real sheets."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import psycopg
import pytest

from backend.app.ingest import source_questions as Q
from backend.app.ingest.xlsx import read_workbook

CFG = json.loads(Q.CONFIG.read_text(encoding="utf-8"))
TUN = Q.tunables()
SRC = Q.REPO / CFG["dir"]
PRESENT = [e for e in CFG["files"] if (SRC / e["file"]).exists()]
needs_sheets = pytest.mark.skipif(not PRESENT, reason="question sheets not present")
HEADER = ["Q No.", "Topic", "Reference Book & Problem #", "Question Statement", "Problem Type",
          "Key Answer / Solution Hint"]
# the only rows of the real sheets that do not load: textbook-index cells copied into the question columns
KNOWN_REJECTS = {"CHE261!102", "CHE261!103", "CHE352!102", "CHE352!103"}


# ---------------------------------------------------------------- a minimal .xlsx writer (inline strings)
def _col(i: int) -> str:
    s = ""
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def write_xlsx(path: Path, sheets: dict[str, list[list[str]]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    with zipfile.ZipFile(path, "w") as z:
        entries, rels = [], []
        for i, (name, rows) in enumerate(sheets.items(), 1):
            entries.append(f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>')
            rels.append(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml" '
                        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"/>')
            body = "".join(
                f'<row r="{rn}">' + "".join(
                    f'<c r="{_col(cn)}{rn}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
                    for cn, v in enumerate(row, 1) if v != "") + "</row>"
                for rn, row in enumerate(rows, 1))
            z.writestr(f"xl/worksheets/sheet{i}.xml", f"<worksheet {ns}><sheetData>{body}</sheetData></worksheet>")
        z.writestr("xl/workbook.xml", f"<workbook {ns} {rns}><sheets>{''.join(entries)}</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(rels) + "</Relationships>")
    return path


def q(n: int, topic: str, text: str, kind: str = "Theory", answer: str = "ans") -> list[str]:
    return [f"{n}.0", topic, "Some Book, Ch 1", text, kind, answer]


def setup_source(tmp_path: Path, sheets: dict[str, list[list[str]]], dept: str = "CHE",
                 extra_files: tuple[dict, ...] = ()) -> Path:
    """A repo-like tmp dir with one workbook and a config naming it (plus ``extra_files``); returns the config."""
    write_xlsx(tmp_path / "qb" / f"{dept}_sheet.xlsx", sheets)
    cfg = {**CFG, "dir": "qb", "files": [{"file": f"{dept}_sheet.xlsx", "dept": dept,
                                          "source_key": f"question_bank_{dept.lower()}"}, *extra_files]}
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(cfg))
    return p


def small_sheets(*, drop_last: bool = False, answer: str = "1128.4 kg/h") -> dict[str, list[list[str]]]:
    rows = [HEADER, q(1, "Heat Exchanger Design", "Size a shell and tube exchanger for 2 kg/s of water.",
                      "Numerical Calculation", answer),
            q(2, "Boiling", "Explain the boiling curve and the critical heat flux.", "Conceptual / Derivation"),
            q(3, "Boiling", "Explain   the boiling curve and the critical heat flux. ", "Theory"),   # duplicate
            q(4, "Condensation", "Derive Nusselt film condensation on a vertical plate.", "Proof / Derivation", "")]
    if drop_last:
        rows = rows[:-1]
    return {"Overview": [["Tab / Course Code", "Title"], ["CHE212_HMT", "Heat and Mass Transfer"]],
            "CHE212_HMT": rows,
            "XYZ999_Ghost": [HEADER, q(1, "Anything", "A question on a course nobody ingested.")]}


def add_catalogue(url: str) -> None:
    with psycopg.connect(url) as c:
        c.execute("INSERT INTO kb.catalogue_course (code, catalogue_year, in_current_catalogue, title, topics) "
                  "VALUES ('CHE212', '2026', true, 'Heat and Mass Transfer', %s)",
                  [json.dumps(["Modes of heat transfer", "Boiling", "Condensation", "Heat Exchanger Design"])])


def count(url: str, sql: str, args=()) -> int:
    with psycopg.connect(url) as c:
        return c.execute(sql, args).fetchone()[0]


# ---------------------------------------------------------------- pure
def test_tab_names_give_their_course_codes():
    assert Q.tab_courses("AE361_462_Struct2_Design2", {}) == ["AE361", "AE462"]
    assert Q.tab_courses("CHM303_CHM401", {}) == ["CHM303", "CHM401"]
    assert Q.tab_courses("EE301_DSP_EM", {}) == ["EE301"]
    assert Q.tab_courses("AE201M_Intro", {}) == ["AE201M"]
    assert Q.tab_courses("Overview", {}) == []
    assert Q.tab_courses("Overview", {"Overview": ["X101"]}) == ["X101"]


def test_problem_type_maps_by_its_first_word_and_unknown_words_are_none():
    words = Q.type_index(CFG)
    assert Q.question_type("Proof / Computation", words) == "descriptive"
    assert Q.question_type("Computation / Proof", words) == "numeric"
    assert Q.question_type("Coding / Theory", words) == "code"
    assert Q.question_type("", words) == "unknown"
    assert Q.question_type("Interpretive dance", words) is None


def test_topics_match_exactly_by_containment_or_fuzzily_and_never_across_courses():
    m = Q.TopicMatcher({"C1": ["Heat Exchanger Design", "Bilinear and quadratic forms", "Heat equation"]}, TUN)
    assert m.match("C1", "heat exchanger design")[:2] == ("Heat Exchanger Design", "exact")
    assert m.match("C1", "Heat Equation: Convolution with Gaussian")[:2] == ("Heat equation", "contains")
    assert m.match("C1", "Bilinear & Quadratic Forms")[:2] == ("Bilinear and quadratic forms", "fuzzy")
    assert m.match("C1", "Mass transfer")[0] == ""
    assert m.match("C2", "Heat equation")[0] == ""


@needs_sheets
def test_the_real_sheets_parse_with_no_rejects_beyond_the_known_shifted_rows():
    catalogue = {c: [] for c in ("CHE212", "CS201")}
    total, rejects, ids = 0, set(), set()
    for e in PRESENT:
        rows, issues, summary = Q.build(f"x/{e['file']}", read_workbook(SRC / e["file"]), e, CFG, catalogue, TUN)
        rejects |= {i["key"] for i in issues if i["level"] == "reject"}
        total += len(rows)
        ids |= {r["question_id"] for r in rows}
        assert all(r["source_kind"] == "dept_sheet" and r["course_kind"] == "catalogue" for r in rows)
        assert all(r["serve_verbatim"] is False and r["content_status"] == "text" for r in rows)
        assert all(r["question_id"].startswith(f"sheet:{e['dept']}:") for r in rows)
        assert "iit" not in json.dumps([r["question_id"] for r in rows]).lower()
    assert rejects <= KNOWN_REJECTS
    assert len(ids) == total and total > 8000


@needs_sheets
def test_the_textbook_index_and_the_header_fallback_are_read():
    che = next(e for e in PRESENT if e["dept"] == "CHE")
    rows, _, summary = Q.build("x", read_workbook(SRC / che["file"]), che, CFG, {}, TUN)
    first = next(r for r in rows if r["source_sheet"] == "CHE251" and r["extra"]["q_no"] == 1)
    assert first["extra"]["textbook_index"]["textbook_exercise"] == "Exercise 4.3"
    assert first["extra"]["textbook_index"]["book"].startswith("Felder & Rousseau")
    assert {"CHE200", "CHE453"} <= set(summary["skipped_tabs"])  # no question text in these tabs
    cse = next((e for e in PRESENT if e["dept"] == "CSE"), None)
    if cse:
        rows, issues, _ = Q.build("x", read_workbook(SRC / cse["file"]), cse, CFG, {}, TUN)
        assert sum(r["source_sheet"] == "CS202M" for r in rows) == 100
        assert any(i["key"] == "CS202M" and "default column order" in i["reason"] for i in issues)


# ---------------------------------------------------------------- database
def test_load_reload_and_dry_run(pg, db_url, tmp_path):
    add_catalogue(db_url)
    cfg = setup_source(tmp_path, small_sheets())
    dry = Q.load(pg, config=cfg, repo=tmp_path, dry_run=True, tun=TUN)
    assert dry["runs"]["question_bank_che"]["inserted"] == 4
    assert count(db_url, "SELECT count(*) FROM kb.source_question") == 0

    first = Q.load(pg, config=cfg, repo=tmp_path, tun=TUN)
    run = first["runs"]["question_bank_che"]
    assert run["inserted"] == 4 and first["kb_rebuilt"] and len(first["kb_rebuilt"]) == 1
    with psycopg.connect(db_url) as c:
        rows = {r[0]: r for r in c.execute(
            "SELECT source_sheet || '!' || source_row, course_ref, reference_status, question_type, answer_status, "
            "topic_matched, course_title, extra, source_file, ingest_run_id FROM kb.source_question")}
    assert rows["CHE212_HMT!2"][1:7] == ("CHE212", "resolved", "numeric", "given", "Heat Exchanger Design",
                                         "Heat and Mass Transfer")
    assert rows["CHE212_HMT!5"][4] == "missing"
    assert rows["CHE212_HMT!3"][7]["duplicate_rows"] == [{"sheet": "CHE212_HMT", "row": 4, "q_no": 3}]
    assert "CHE212_HMT!4" not in rows
    assert rows["XYZ999_Ghost!2"][1:3] == ("XYZ999", "pending_reference")
    assert rows["CHE212_HMT!2"][8] == "qb/CHE_sheet.xlsx" and rows["CHE212_HMT!2"][9] == run["run_id"]
    assert any("pending_reference" in x["reason"] for x in run["rejects"])

    again = Q.load(pg, config=cfg, repo=tmp_path, tun=TUN)
    r2 = again["runs"]["question_bank_che"]
    assert (r2["inserted"], r2["updated"], r2["invalidated"], r2["unchanged"]) == (0, 0, 0, 4)
    assert again["kb_rebuilt"] == []


def test_a_changed_answer_updates_and_a_dropped_question_is_invalidated_with_history(pg, db_url, tmp_path):
    add_catalogue(db_url)
    Q.load(pg, config=setup_source(tmp_path, small_sheets()), repo=tmp_path, tun=TUN)
    out = Q.load(pg, config=setup_source(tmp_path, small_sheets(drop_last=True, answer="1130 kg/h")),
                 repo=tmp_path, tun=TUN)
    r = out["runs"]["question_bank_che"]
    assert (r["updated"], r["invalidated"]) == (1, 1)
    assert count(db_url, "SELECT count(*) FROM kb.source_question") == 4  # never deleted
    assert count(db_url, "SELECT count(*) FROM kb.source_question WHERE invalid_at IS NOT NULL") == 1
    assert count(db_url, "SELECT count(*) FROM kb.source_question WHERE answer = '1130 kg/h' AND version = 2") == 1
    assert count(db_url, "SELECT count(*) FROM kb.source_question_history") == 2


def test_a_reload_never_touches_another_source_kind_or_an_admin_edit(pg, db_url, tmp_path):
    add_catalogue(db_url)
    Q.load(pg, config=setup_source(tmp_path, small_sheets()), repo=tmp_path, tun=TUN)
    with psycopg.connect(db_url) as c:
        c.execute("INSERT INTO kb.source_question (question_id, source_kind, source_file, course_kind, course_ref, "
                  "reference_status, dept, question_text, question_type, content_status, answer_status) VALUES "
                  "('nptel:CHE:1', 'nptel_assignment', 'n.json', 'nptel', '103102211', 'resolved', 'CHE', 'Q?', "
                  "'descriptive', 'text', 'missing')")
        c.execute("UPDATE kb.source_question SET answer = 'fixed by admin', origin = 'admin' "
                  "WHERE source_sheet = 'CHE212_HMT' AND source_row = 2")
    out = Q.load(pg, config=setup_source(tmp_path, small_sheets(drop_last=True, answer="new")), repo=tmp_path,
                 tun=TUN)
    r = out["runs"]["question_bank_che"]
    assert r["conflicts"] == 1 and r["invalidated"] == 1
    assert count(db_url, "SELECT count(*) FROM kb.source_question WHERE answer = 'fixed by admin'") == 1
    assert count(db_url, "SELECT count(*) FROM kb.source_question WHERE source_kind = 'nptel_assignment' "
                         "AND invalid_at IS NULL AND version = 1") == 1


def test_a_missing_file_is_reported_not_raised(pg, db_url, tmp_path):
    cfg = setup_source(tmp_path, small_sheets(), extra_files=(
        {"file": "MSE_absent.xlsx", "dept": "MSE", "source_key": "question_bank_mse"},))
    out = Q.load(pg, config=cfg, repo=tmp_path, tun=TUN)
    assert out["missing"] == ["qb/MSE_absent.xlsx"]
    assert set(out["runs"]) == {"question_bank_che"}


def test_the_checks_hold_under_raw_writes(pg, db_url):
    bad = [  # text status with no text; link_only with no link; an NPTEL source on a catalogue course
        "('a', 'dept_sheet', 'f', 'catalogue', 'resolved', '', 'descriptive', 'text', 'missing')",
        "('b', 'dept_sheet', 'f', 'catalogue', 'resolved', '', 'descriptive', 'link_only', 'missing')",
        "('c', 'nptel_assignment', 'f', 'catalogue', 'resolved', 'Q', 'descriptive', 'text', 'missing')",
        "('d e', 'dept_sheet', 'f', 'catalogue', 'resolved', 'Q', 'descriptive', 'text', 'missing')"]
    for values in bad:
        with psycopg.connect(db_url) as c, pytest.raises(psycopg.errors.CheckViolation):
            c.execute("INSERT INTO kb.source_question (question_id, source_kind, source_file, course_kind, "
                      "reference_status, question_text, question_type, content_status, answer_status) VALUES "
                      + values)


@needs_sheets
def test_the_real_sheets_load_end_to_end_and_reload_to_zero_changes(pg, db_url):
    from backend.app.ingest import courses as C

    C.load_all(pg)
    first = Q.load(pg, tun=TUN)
    loaded = sum(r["inserted"] for r in first["runs"].values())
    assert loaded == count(db_url, "SELECT count(*) FROM kb.source_question") > 8000
    assert {x["key"] for r in first["runs"].values() for x in r["rejects"] if x["level"] == "reject"} \
        <= KNOWN_REJECTS
    assert count(db_url, "SELECT count(*) FROM kb.source_question WHERE reference_status = 'resolved'") > 7000
    second = Q.load(pg, tun=TUN)
    assert all(r["inserted"] == r["updated"] == r["invalidated"] == 0 for r in second["runs"].values())
    assert second["kb_rebuilt"] == []
