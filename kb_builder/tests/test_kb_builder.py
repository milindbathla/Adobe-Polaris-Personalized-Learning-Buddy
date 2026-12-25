"""kb_builder tests: helpers (offline) and one real department, schedule, calendar and Senate file."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kb_builder.academic_calendar import parse_calendar, parse_dates
from kb_builder.catalogue import parse_catalogue, parse_template_cell, programme_type
from kb_builder.common import Issues, norm_code, parse_credits, prerequisites, split_topics
from kb_builder.schedule import parse_meetings, parse_schedule, term_from_name
from kb_builder.senate import meeting_dates, parse_senate

SRC = Path(__file__).resolve().parents[2] / "data" / "Courses of Study"
needs_data = pytest.mark.skipif(not SRC.exists(), reason="source PDFs not present")


def test_codes_and_credits():
    assert norm_code("ChE 212") == "CHE212" and norm_code("SEE-627") == "SEE627" and norm_code("DC - ES303") == "ES303"
    c = parse_credits("3-0-3-0-12")
    assert (c.L, c.T, c.P, c.D, c.C) == (3, 0, 3, 0, 12) and not c.flag
    assert parse_credits("3-0-0-0(9)").C == 9
    assert parse_credits("3-0-0-9").flag  # 4 numbers: flagged, not silently guessed
    assert parse_credits("Seminar") is None


def test_prerequisites_and_topics():
    p = prerequisites("Basic course. Prerequisites: ESC 101, ESO207. Course Content: ...")
    assert p["codes"] == ["ESC101", "ESO207"]
    assert prerequisites("Heat transfer modes.") is None
    t = split_topics("Modes of heat transfer (Conduction, convection, radiation), Boiling; Course Contents: 1. Intro a")
    assert "Modes of heat transfer (Conduction, convection, radiation)" in t and "Boiling" in t
    assert not any(x.lower() in ("course contents", "contents") for x in t)


def test_template_cells_and_types():
    alt = parse_template_cell("CHE655 (12) /CHE668 (9)")
    assert alt[0]["kind"] == "ALTERNATIVE" and [o["code"] for o in alt[0]["options"]] == ["CHE655", "CHE668"]
    assert parse_template_cell("DE-1 (9)")[0] == {"kind": "SLOT", "slot_type": "DE", "index": "1", "credits": "9",
                                                  "raw": "DE-1 (9)"}
    assert parse_template_cell("SCHEME-2 HSS-I (9-11)")[0]["credits"] == "9-11"
    assert programme_type("Template for five year dual-degree program (Category A)") == "DD_A"
    assert programme_type("Template for the BTH program in CSE") == "BT_HONOURS"


def test_schedule_helpers():
    assert term_from_name("Course_Schedule_2026-27-2.pdf") == {"term": "2026-27-II", "parity": "EVEN",
                                                                "alias": "2027-EVEN"}
    m = parse_meetings("M (EEM117) W (EEM117) 12:00-13:00 ,F (L06) 9:00-10:00")
    assert [(x["day"], x["start"]) for x in m] == [("MON", "12:00"), ("WED", "12:00"), ("FRI", "09:00")]
    assert [x["day"] for x in parse_meetings("TThF 12:00-13:00")] == ["TUE", "THU", "FRI"]


def test_dates():
    from datetime import date
    assert meeting_dates("05, 06-01-2026") == ("2026-01-05", "2026-01-06")
    assert parse_dates("Jan 5 – Jan 10, 2027 (Tue - Sun)") == [date(2027, 1, 5), date(2027, 1, 10)]
    assert parse_dates("July 15 (Thurs)", (date(2027, 5, 1), date(2027, 7, 31))) == [date(2027, 7, 15)]


@needs_data
def test_che_catalogue_end_to_end():
    iss = Issues()
    r = parse_catalogue(SRC / "courses_nov26" / "CHE-CoS26.pdf", "CHE", "2026", iss)
    by = {c["code"]: c for c in r["courses"]}
    assert len(by) == 61
    assert by["CHE212"]["title"] == "HEAT TRANSFER" and by["CHE212"]["credits"]["C"] == 12
    assert by["CHE213"]["title"].startswith("MASS TRANSFER")  # the real catalogue, not the placeholder KB
    assert "Boiling" in by["CHE212"]["topics"] and "Incropera" in by["CHE212"]["references"]
    types = {t["programme_type"] for t in r["templates"]}
    assert {"BT", "BT_HONOURS", "BTM", "DD_A", "DD_B", "DOUBLE_MAJOR"} <= types
    bt = next(t for t in r["templates"] if t["programme_type"] == "BT")
    assert bt["totals"]["Semester 1"] == "55" and any(i.get("code") == "CHE212" for i in bt["semesters"]["Semester 4"])
    assert any(c["programme"] == "BTH" and c["min_cpi"] == 8.0 for c in r["cpi_criteria"])
    assert r["minors"] and "CHE212" in r["minors"][0]["courses"]


@needs_data
def test_page_break_rows_are_stitched():
    r = parse_catalogue(SRC / "courses_nov26" / "AE-CoS26.pdf", "AE", "2026", Issues())
    by = {c["code"]: c for c in r["courses"]}
    assert by["AE311"]["title"] == "COMPRESSIBLE AERODYNAMICS" and by["AE311"]["credits"]["C"] == 9
    assert by["AE321"]["title"] == "FLIGHT MECHANICS" and by["AE321"]["references"]
    assert by["AE209"].get("cross_listed") == ["ESO209A"]


@needs_data
def test_schedule_drops_instructors_and_reads_both_formats():
    for name, term in (("Course_Schedule_2026-27-1.pdf", "2026-27-I"), ("Course_Schedule_2026-27-2.pdf", "2026-27-II")):
        s = parse_schedule(SRC / "Course Schedule" / name)
        dump = json.dumps(s)
        assert s["term"] == term and len(s["offerings"]) > 600
        assert "@institute" not in dump and "instructor" not in dump.lower()
        assert sum(1 for o in s["offerings"] if o["meetings"].get("lecture")) > 300


@needs_data
def test_calendar_flags_source_errors():
    iss = Issues()
    c = parse_calendar(SRC / "DOAA calender" / "Calendar-2027.pdf", iss)
    kinds = {e["kind"] for e in c["events"]}
    assert {"PRE_REGISTRATION", "ADD_DROP", "MID_SEM_EXAM", "END_SEM_EXAM", "BREAK"} <= kinds
    pre = next(e for e in c["events"] if e["kind"] == "PRE_REGISTRATION" and e["term"] == "2026-27-II"
               and e["audience"] == "Students")
    assert (pre["start"], pre["end"]) == ("2027-04-05", "2027-04-14")
    assert any("2026-06-11" in i.message for i in iss.rows)  # summer 2027 row printed with year 2026


@needs_data
def test_senate_change_log():
    z = parse_senate(SRC / "Senate Minutes" / "Important-Senate-Decisions-2026.pdf")
    it = next(i for i in z["items"] if "Chemical Engineering Department" in i["description"])
    assert it["meeting_start"] == "2026-01-05" and "CHE" in it["departments"] and it["kind"] == "CHANGE_LOG"
