"""Parsers and redaction: pure code, no database."""
from __future__ import annotations

import io
import zipfile

from pathlib import Path

import pytest

from onboarding import config as C
from onboarding import documents as D
from onboarding import gradesheet as GS
from onboarding import resume as RS

GRADES = C.thresholds()["evidence"]["grade_scale"]

SHEET = """Name: Test Student
Roll No: 230999
Email: someone@example.org   Phone: +91 98765 43210
Programme: B.Tech Chemical Engineering
Academic Year 2023-24 / I
MTH101A  Mathematics-I        11  A
CHM101A  Chemistry Lab         3  B+
ESC101A  Fundamentals of Computing 14 F
SPI: 8.1
Academic Year 2023-24 / II
MTH102A  Mathematics-II       11  B
PHY102A  Physics-II           11  IP
CHE211  Fluid Mechanics        9
CPI: 7.9
"""


def _doc(text: str, **kw) -> D.Document:
    return D.read("sheet.txt", text.encode(), allowed=["txt", "pdf", "csv"], max_bytes=10**6, **kw)


def test_redaction_drops_identity_and_contacts():
    doc = _doc(SHEET)
    joined = "\n".join(doc.lines)
    assert "Test Student" not in joined and "someone@example.org" not in joined
    assert "98765" not in joined and "230999" not in joined
    assert doc.redactions["identity_line"] >= 1 and doc.redactions["email"] == 1 and doc.redactions["phone"] == 1
    # credit columns next to a year are not phone numbers
    assert any("MTH101A" in ln and "11" in ln for ln in doc.lines)


def test_gradesheet_rows_terms_and_status():
    ext = GS.parse_lines(_doc(SHEET).lines, GRADES)
    rows = {r.code: r for r in ext.courses}
    assert rows["MTH101A"].grade == "A" and rows["MTH101A"].term == "2023-ODD" and rows["MTH101A"].credits == 11
    assert rows["CHM101A"].grade == "B+"
    assert rows["ESC101A"].status == "backlog"                    # fail grade -> backlog
    assert rows["PHY102A"].status == "current" and rows["PHY102A"].grade is None   # in progress
    assert rows["CHE211"].grade is None and rows["CHE211"].status == "current"     # no grade is not a failure
    assert rows["MTH102A"].term == "2024-EVEN"   # 2023-24 / II is Jan-May 2024
    assert ext.cpi == 7.9 and ext.spi == {"2023-ODD": 8.1}
    assert ext.programme_hint and "Tech" in ext.programme_hint


def test_manual_rows_with_engine_terms_and_relative_semesters():
    ext = GS.parse_lines(["MTH101 A 2024-ODD", "Semester 2", "CHE221 B"], GRADES)
    assert [(r.code, r.term) for r in ext.courses] == [("MTH101", "2024-ODD"), ("CHE221", "SEM2")]
    GS.resolve_relative_terms(ext, 2024)
    assert ext.courses[1].term == "2025-EVEN"   # semester 2 of a 2024 entry


def test_terms_use_the_engines_calendar_year_labels():
    warn: list[str] = []
    assert GS._term_from("Spring 2025", warn) == "2025-EVEN"
    assert GS._term_from("Summer 2025", warn) == "2025-EVEN" and warn   # no summer term in the engines
    assert GS._term_from("Fall 2024", []) == "2024-ODD"


def test_docx_read_with_standard_library():
    xml = ('<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           "<w:body><w:p><w:r><w:t>Projects</w:t></w:r></w:p><w:p><w:r><w:t>- Built a CFD solver in Python"
           "</w:t></w:r></w:p></w:body></w:document>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    doc = D.read("cv.docx", buf.getvalue(), allowed=["docx"], max_bytes=10**6)
    assert doc.readable and doc.lines == ["Projects", "- Built a CFD solver in Python"]


def test_unsupported_and_empty_files_are_unreadable_not_errors():
    assert not D.read("x.png", b"\x89PNG", allowed=["pdf"], max_bytes=100).readable
    assert not D.read("x.txt", b"   \n  ", allowed=["txt"], max_bytes=100).readable


def test_resume_sections_and_links():
    lines = _doc("Projects\n- Heat exchanger model, code on github.com/someone/hx\n  continued line\n"
                 "Positions of Responsibility\n- Secretary, Robotics Club 2023 - 2024\nSkills\nPython, SQL\n").lines
    items = RS.split_items(lines)
    assert items[0][0] == "projects" and "continued line" in items[0][1] and "[link]" in items[0][1]
    assert "someone" not in items[0][1]
    assert items[1][0] == "por" and items[2] == ("skills", "Python, SQL")


def test_name_after_a_roll_number_on_the_same_line_is_dropped():
    for line in ("Roll Number: 123456 Student Name: SOMEONE", "Roll Number: 123456 | Student Name: SOMEONE",
                 "| Roll No | S5002 |  Name | SOMEONE |", "| Student Name | SOMEONE |"):
        doc = _doc(line)
        assert "SOMEONE" not in " ".join(doc.lines) and "S5002" not in " ".join(doc.lines), line


# the shape Mistral OCR returned for test-data/S5002-gradesheet.pdf (rows shortened), plus bold labels
OCR_MARKDOWN = """# GRADE SHEET

Roll Number: S5002 Student Name: Someone Madeup

**Programme:** B.Tech Chemical Engineering

**CPI:** 8.77

Semester 1: 2025-ODD

|  Course Code | Course Title | Credits | Grade  |
| --- | --- | --- | --- |
|  CHM112 | General Chemistry: Physical Chemistry | 4 | B  |
|  PHY112 | Classical Dynamics | 11 | A*  |

## Semester 2: 2026-EVEN

|  ESC102N | Introduction to Electronics | 5 | B+  |
"""


def _blank_pdf() -> bytes:
    from pypdf import PdfWriter
    w, buf = PdfWriter(), io.BytesIO()
    w.add_blank_page(width=200, height=200)
    w.write(buf)
    return buf.getvalue()


def _scan() -> D.Document:
    return D.read("scan.pdf", _blank_pdf(), allowed=["pdf"], max_bytes=10**6)


def test_scanned_pdf_is_not_sent_anywhere_unless_ocr_is_on(monkeypatch):
    monkeypatch.delenv("ONBOARDING_OCR", raising=False)
    monkeypatch.setattr(D, "_ocr_text", lambda data: pytest.fail("OCR called while off"))
    doc = _scan()
    assert not doc.readable and "No text found" in doc.message


def test_scanned_pdf_is_read_redacted_and_parsed(monkeypatch):
    monkeypatch.setenv("ONBOARDING_OCR", "mistral")
    monkeypatch.setattr(D, "_ocr_text", lambda data: OCR_MARKDOWN)
    doc = _scan()
    joined = "\n".join(doc.lines)
    assert doc.readable and "Madeup" not in joined and "S5002" not in joined
    ext = GS.parse_lines(doc.lines, GRADES)
    assert [(r.code, r.grade, r.term, r.credits, r.title) for r in ext.courses] == [
        ("CHM112", "B", "2025-ODD", 4, "General Chemistry: Physical Chemistry"),
        ("PHY112", "A*", "2025-ODD", 11, "Classical Dynamics"),
        ("ESC102N", "B+", "2026-EVEN", 5, "Introduction to Electronics")]
    assert ext.cpi == 8.77 and ext.terms == ["2025-ODD", "2026-EVEN"] and ext.programme_hint


def test_failed_ocr_is_unreadable_not_an_error(monkeypatch):
    def boom(data):
        raise RuntimeError("secret detail")
    monkeypatch.setenv("ONBOARDING_OCR", "mistral")
    monkeypatch.setattr(D, "_ocr_text", boom)
    doc = _scan()
    assert not doc.readable and "RuntimeError" in doc.message and "secret" not in doc.message


def test_text_pdf_is_never_sent_to_ocr(monkeypatch):
    import pymupdf
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), "MTH101 A 2024-ODD")
    for mode in ("local", "mistral"):
        monkeypatch.setenv("ONBOARDING_OCR", mode)
        for name in ("_ocr_text", "_local_ocr_text"):
            monkeypatch.setattr(D, name, lambda data: pytest.fail("OCR called on a PDF with text"))
        assert D.read("sheet.pdf", pdf.tobytes(), allowed=["pdf"], max_bytes=10**6).lines == ["MTH101 A 2024-ODD"]


def test_local_ocr_never_falls_back_to_the_outside_service(monkeypatch):
    def missing(data):
        raise ImportError("rapidocr")
    monkeypatch.setenv("ONBOARDING_OCR", "local")
    monkeypatch.setattr(D, "_ocr_text", lambda data: pytest.fail("scan sent out in local mode"))
    monkeypatch.setattr(D, "_local_ocr_text", missing)
    doc = _scan()
    assert not doc.readable and "ImportError" in doc.message
    monkeypatch.setattr(D, "_local_ocr_text", lambda data: OCR_MARKDOWN)
    assert _scan().readable


def test_local_ocr_reads_a_tilted_grade_sheet(monkeypatch):
    pytest.importorskip("rapidocr")
    import pymupdf
    source = pymupdf.open(Path(__file__).resolve().parents[2] / "test-data" / "S5002-gradesheet.pdf")
    scan = pymupdf.open()
    for page in source:
        pix = page.get_pixmap(matrix=pymupdf.Matrix(150 / 72, 150 / 72).prerotate(2), alpha=False)
        scan.new_page(width=page.rect.width, height=page.rect.height).insert_image(page.rect, stream=pix.tobytes("png"))
    monkeypatch.setenv("ONBOARDING_OCR", "local")
    doc = D.read("scan.pdf", scan.tobytes(), allowed=["pdf"], max_bytes=10**7)
    ext = GS.parse_lines(doc.lines, GRADES)
    got = {f"{r.code} {r.grade} {r.term} {r.credits:g}" for r in ext.courses}
    assert len(ext.courses) == 18 and ext.cpi == 8.77
    assert {"CHM112 B 2025-ODD 4", "PHY112 A 2025-ODD 11", "TA111 C+ 2025-ODD 9", "MTH112 B+ 2025-ODD 6",
            "ESC102N B+ 2026-EVEN 5", "PE112 B 2026-EVEN 3"} <= got
    assert "Exampleton" not in "\n".join(doc.lines)


def test_term_column_before_the_course_code():
    ext = GS.parse_lines(["| Term | Code | Title | Credits | Grade |", "| 2025-ODD | CHM112 | Chemistry | 4 | B |",
                          "| 2026-EVEN | ESC111 | Computing | 7 | A |"], GRADES)
    assert [(r.code, r.grade, r.term, r.credits) for r in ext.courses] == [
        ("CHM112", "B", "2025-ODD", 4), ("ESC111", "A", "2026-EVEN", 7)]


@pytest.mark.parametrize("line", ["CPI: 8.5", "CGPA: 8.5", "my CPI is 8.5", "| CGPA | 8.5 |", "CPI - 8.5"])
def test_cpi_is_read_however_it_is_written(line):
    cfg = C.thresholds()["evidence"]["grade_scale"]
    assert GS.parse_lines(["MTH101 A 2024-ODD", line], cfg).cpi == 8.5


def test_a_table_row_wrapped_over_lines_is_read_with_its_term_and_the_printed_spi():
    from onboarding import gradesheet as GS
    from onboarding.config import thresholds
    ext = GS.parse_lines([
        "1 2025-26 1 ESC111M FUNDAMENTALS OF", "COMPUTING - I", "IC B 7 NA",
        "2 2025-26 1 ETH111 PRACTICAL ETHICS", "IC S 3 NA",
        "3 2025-26 1 MTH111M SINGLE VARIABLE", "CALCULUS", "10/11/2026, 03:13 Portal", "1/3", "IC C 6 NA",
        "CPI/SPI -- 7.1 / 7.1",
        "4 2025-26 2 MTH113M LINEAR ALGEBRA IC B+ 6 NA",
        "CPI/SPI -- 7.4 / 7.7",
    ], thresholds()["evidence"]["grade_scale"])
    assert [(r.code, r.grade, r.credits, r.term) for r in ext.courses] == [
        ("ESC111M", "B", 7, "2025-ODD"), ("ETH111", "S", 3, "2025-ODD"), ("MTH111M", "C", 6, "2025-ODD"),
        ("MTH113M", "B+", 6, "2026-EVEN")]
    assert ext.cpi == 7.4 and ext.spi == {"2025-ODD": 7.1, "2026-EVEN": 7.7}


def test_markdown_profile_programme_summer_and_unsuccessful_grades():
    md = """## Student S034 · JSON assessment
**Programme / year** B.Tech. Chemical Engineering · Year 5, Semester 9 (extended degree)
**CPI** 5.83/10 · 211 credits earned (including 1.5 marked extra) · No outstanding backlogs
### Courses completed
- **Semester 3** — CHE201 (B), CHE251 (E), ESO208A (X). Term GPA 3.52, cumulative GPA 4.45.
- **Semester 4** — CHE212 (D), CHE221 (F). Term GPA 3.14, cumulative GPA 4.07.
- **Summer term 2** — ART402 (C), CHE221 (D, repeat of CHE221). Term GPA 5.57, cumulative GPA 4.41.
**Current courses (registered)** CHE659, SPA613M. These total 7.0 credits.
"""
    cfg = {**C.thresholds()["evidence"]["grade_scale"], "fail": ["E", "F", "X"]}
    doc = D.read("S034.md", md.encode("utf-8"), allowed=["md", "pdf", "txt", "csv"], max_bytes=10**6)
    ext = GS.parse_lines(doc.lines, cfg)
    assert ext.programme_hint == "B.Tech. Chemical Engineering"
    assert ext.year_of_study == 5
    assert ext.current_semester == 9
    assert ext.cpi == 5.83
    assert ext.earned_credits == 211.0
    assert "SEM9" not in ext.terms
    assert ext.spi["SEM3"] == 3.52
    assert ext.spi["SEM4"] == 3.14  # Summer term 2 Term GPA (5.57) must not overwrite Semester 4 SPI
    by_code = {r.code: r for r in ext.courses}
    assert by_code["CHE251"].status == "backlog" and by_code["ESO208A"].status == "backlog"
    assert by_code["CHE221"].grade == "D" and by_code["CHE221"].status == "completed"
    assert by_code["CHE659"].status == "current" and by_code["SPA613M"].status == "current"
    assert any("Summer term 2" in w for w in ext.warnings)


def test_a_term_header_after_a_summer_term_is_not_a_summer_term():
    ext = GS.parse_lines(["Summer term 1  SPI: 6.0", "MTH101 A", "2024-ODD", "MTH102 B", "SPI: 7.0", "SPI: 7.5"], GRADES)
    assert ext.spi["SEM2"] == 6.0
    assert list(ext.spi.values())[-1] == 7.5   # a later SPI of an ordinary term replaces the earlier one


def test_a_semester_header_naming_the_programme_is_a_term_not_programme_metadata():
    ext = GS.parse_lines(["Semester 3  B.Tech Chemical Engineering", "MTH201 A"], GRADES)
    assert "SEM3" in ext.terms and ext.courses and ext.courses[0].term == "SEM3"
