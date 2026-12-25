"""Global reference data in kb (backend/app/ingest/reference.py, migration 0015, decisions D34 and D35): the
rulebook, per-term offerings without class times, the academic calendar and competitive exams, and the readers
that now use them instead of JSON files (rulebook loader, Calendar Object, orchestrator registration dates)."""
from __future__ import annotations

import json
from datetime import datetime

import psycopg
import pytest

from backend.app.ingest import reference as RF
from recommendation_system.src.rulebook import loader as RB

IST = datetime.fromisoformat("2027-02-15T08:00:00+05:30").tzinfo


def q(url: str, sql: str, args=()):
    with psycopg.connect(url) as c:
        cur = c.execute(sql, args)
        return cur.fetchall() if cur.description else None  # an UPDATE returns no rows


def n(url: str, table: str) -> int:
    return q(url, f"SELECT count(*) FROM {table} WHERE invalid_at IS NULL")[0][0]


@pytest.fixture
def loaded(pg, db_url, monkeypatch):
    out = RF.load_all(pg)
    monkeypatch.setenv("KB_DATABASE_URL", db_url)
    return out


def _expected_offerings() -> int:
    return sum(len(json.loads(f.read_text(encoding="utf-8"))["offerings"])
               for f in sorted(RF.OFFERINGS_DIR.glob("offerings_*.json")))


# ---------------------------------------------------------------- loading
def test_load_counts_match_the_seed_files(loaded, db_url):
    src = json.loads(RF.RULEBOOK_FILE.read_text(encoding="utf-8"))
    acad = json.loads(RF.ACADEMIC_CALENDAR_FILE.read_text(encoding="utf-8"))["events"]
    exams = json.loads(RF.EXAMS_FILE.read_text(encoding="utf-8"))["exams"]
    assert n(db_url, "kb.rule") == len(src["rules"]) == 83
    assert n(db_url, "kb.rule_vocabulary") == len(src["vocabulary"])
    assert n(db_url, "kb.offering") == _expected_offerings()
    assert n(db_url, "kb.academic_event") == len(acad) == 72
    assert n(db_url, "kb.competitive_exam") == len(exams)
    assert all(r["rejected"] == 0 and r["status"] == "done" for r in loaded.values()), loaded


def test_second_load_changes_nothing(loaded, pg):
    again = RF.load_all(pg)
    for name, r in again.items():
        assert (r["inserted"], r["updated"], r["invalidated"]) == (0, 0, 0), name
        assert r["kb_rebuilt"] is None


def test_offerings_keep_which_term_and_half_but_no_class_times(loaded, db_url):
    cols = {r[0] for r in q(db_url, "SELECT column_name FROM information_schema.columns "
                                    "WHERE table_schema = 'kb' AND table_name = 'offering'")}
    assert not cols & {"meetings", "day", "start", "end", "room"}
    assert q(db_url, "SELECT count(*) FROM kb.offering WHERE extra ? 'meetings'")[0][0] == 0
    halves = dict(q(db_url, "SELECT half, count(*) FROM kb.offering GROUP BY half"))
    assert set(halves) == {"full", "first", "second"} and halves["first"] > 0 and halves["second"] > 0
    ta = q(db_url, "SELECT section, credits, course_types FROM kb.offering WHERE code = 'TA111' "
                   "AND term = '2026-27-I' ORDER BY section")
    assert [r[0] for r in ta][:2] == ["A", "B"] and ta[0][1] == 9.0 and ta[0][2] == ["IC"]


def test_half_of_normalises_the_schedule_modes():
    assert [RF.half_of(m) for m in ("REGULAR", "FIRST-HALF", "FIRSTHALF", "SECONDHALF", "SO,IC / SECOND-HALF",
                                    "SO,OE,MINO R / FIRST-HALF", "SO / REGULAR")] == \
        ["full", "first", "first", "second", "second", "first", "full"]


def test_event_ids_are_stable_and_ignore_whitespace():
    a = RF.event_id("2027-EVEN", "MID_SEM_EXAM", "Mid Semester  Examination", None)
    assert a == RF.event_id("2027-EVEN", "MID_SEM_EXAM", "Mid Semester Examination", None)
    assert a != RF.event_id("2027-ODD", "MID_SEM_EXAM", "Mid Semester Examination", None)


def test_a_bad_row_is_rejected_and_nothing_is_invalidated(loaded, pg, db_url, tmp_path):
    good = json.loads(RF.EXAMS_FILE.read_text(encoding="utf-8"))
    bad = {"exams": [good["exams"][0], {"exam_id": "x", "name": "", "exam_date": "2028-01-01T09:00:00"}]}
    p = tmp_path / "exams.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    r = RF.load_competitive_exams(pg, path=p)
    assert r["rejected"] == 1 and r["invalidated"] == 0 and r["status"] == "done_with_issues"
    assert n(db_url, "kb.competitive_exam") == len(good["exams"])  # the exam missing from the file is kept


def test_an_admin_edit_is_a_conflict_not_an_overwrite(loaded, pg, db_url):
    q(db_url, "UPDATE kb.competitive_exam SET prep_lead_days = 120, origin = 'admin' WHERE exam_id = 'gate_2028'")
    r = RF.load_competitive_exams(pg)
    assert r["conflicts"] == 1
    assert q(db_url, "SELECT prep_lead_days FROM kb.competitive_exam WHERE exam_id = 'gate_2028'")[0][0] == 120


def test_dry_run_writes_nothing(pg, db_url):
    r = RF.load_all(pg, dry_run=True)
    assert r["rulebook"]["inserted"] > 0 and n(db_url, "kb.rule") == 0 and n(db_url, "kb.offering") == 0


# ---------------------------------------------------------------- the rulebook from kb.rule
def test_rulebook_from_the_db_compiles_like_the_seed_file(loaded, db_url):
    db, f = RB.rulebook_from_db(db_url), RB.load_rulebook()
    assert db.lint_report()["counts"] == f.lint_report()["counts"] == {"COMPILED": 49, "UNFORMALIZED": 33,
                                                                       "DISABLED": 1}
    assert [r.summary() for r in db.rules] == [r.summary() for r in f.rules]
    assert db.vocabulary == f.vocabulary and db.source == f.source and db.path == RB.DB_PATH


def test_cached_rulebook_reads_kb_and_sees_an_edit(loaded, db_url, monkeypatch):
    monkeypatch.setattr(RB, "_refresh_s", lambda: 0.0)
    RB._CACHE.clear()
    rb = RB.cached_rulebook()
    assert rb.by_id("6.1.5-MAX-LOAD").status == RB.COMPILED and RB.cached_rulebook() is rb  # unchanged: same object
    q(db_url, "UPDATE kb.rule SET enabled = false WHERE rule_id = '6.1.5-MAX-LOAD'")  # e.g. through Adminer
    assert RB.cached_rulebook().by_id("6.1.5-MAX-LOAD").status == RB.DISABLED


def test_no_rulebook_loaded_is_a_clear_error(db_url, monkeypatch):
    monkeypatch.setenv("KB_DATABASE_URL", db_url)  # migrated, nothing loaded
    RB._CACHE.clear()
    with pytest.raises(RB.RulebookUnavailable, match="make reference"):
        RB.cached_rulebook()


# ---------------------------------------------------------------- Calendar Object
@pytest.fixture
def calendar(loaded, db_url, tmp_path):
    from agent_gateway.calendar_tools import load_calendar_package
    cal = load_calendar_package()
    store = cal.JSONCalendarStore(base_data_dir=tmp_path, institute=cal.institute.InstituteSource(db_url))
    return cal, cal.CalendarService(store=store)


def test_calendar_shows_only_exam_weeks_and_breaks(calendar):
    cal, svc = calendar
    evs = svc.store.load_institute_events()
    kinds = {e.subtype for e in evs}
    assert kinds == {"MID_SEM_EXAM", "END_SEM_EXAM", "BREAK"}  # no classes, registration, grades (D35)
    assert all(e.student_id == "ALL" and e.source == "ACADEMIC_KB" and e.all_day for e in evs)
    assert {e.busy.value for e in evs if e.subtype == "BREAK"} == {"FREE"}
    # exam windows halve goal study but stay schedulable, and no one moves them (D44; D35 had a blackout)
    exams = [e for e in evs if e.subtype.endswith("EXAM")]
    assert {e.busy.value for e in exams} == {"FREE"} and {e.lock.value for e in exams} == {"HARD"}
    assert {e.impact.goal_hours_factor for e in exams} == {0.5}
    assert not any(e.type.value == "COMPETITIVE_EXAM" for e in evs)  # exams are never added automatically
    mid = next(e for e in evs if e.subtype == "MID_SEM_EXAM" and e.start.year == 2027 and e.start.month == 2)
    assert mid.start.isoformat() == "2027-02-22T00:00:00+05:30"


def test_exams_are_offered_by_goal_and_added_only_when_chosen(calendar):
    cal, svc = calendar
    now = datetime(2027, 2, 15, 8, tzinfo=IST)
    assert [x["exam_id"] for x in svc.exam_options("S2001", {"core_che"}, now)] == ["gate_2028"]
    assert svc.exam_options("S1024", {"sde"}, now) == []
    assert svc.store.get_active_event("S2001", "evt_gate_2028") is None
    ev = svc.add_exam("S2001", "gate_2028")
    assert ev.type.value == "COMPETITIVE_EXAM" and ev.created_by == "STUDENT" and ev.prep.lead_days == 90
    assert svc.add_exam("S2001", "gate_2028").event_id == ev.event_id  # idempotent
    assert [x["added"] for x in svc.exam_options("S2001", {"core_che"}, now)] == [True]
    with pytest.raises(ValueError):
        svc.add_exam("S2001", "no_such_exam")


def test_calendar_without_a_database_still_serves_own_events(tmp_path):
    from agent_gateway.calendar_tools import load_calendar_package
    cal = load_calendar_package()
    src = cal.institute.InstituteSource("postgresql://nobody@127.0.0.1:1/none")
    store = cal.JSONCalendarStore(base_data_dir=tmp_path, institute=src)
    assert store.load_institute_events() == [] and src.status()["available"] is False


# ---------------------------------------------------------------- orchestrator kernel
def test_registration_dates_come_from_kb(loaded):
    from orchestrator.engines import adapters as A
    A._ACAD = None
    d = A.registration_dates("2027-ODD")
    assert d["source"] == "academic_calendar"
    assert d["pre_registration_opens"].isoformat().startswith("2027-04")
