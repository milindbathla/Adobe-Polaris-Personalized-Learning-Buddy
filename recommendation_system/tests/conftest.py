import json
import os
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from recommendation_system.src.pipeline import RecommendationEngine
from recommendation_system.src.storage import DEFAULT_KB_ROOT, DEFAULT_STUDENTS_DIR, JSONStore

SAMPLE_DATA = DEFAULT_KB_ROOT  # kb/ ; sample students live in data/student_state/samples/recommendation
NOW = datetime.fromisoformat("2027-02-15T08:00:00+05:30")  # Monday of 2027-W07


@pytest.fixture
def now():
    return NOW


CALENDAR_SAMPLES = DEFAULT_STUDENTS_DIR.parent / "calendar"  # the Calendar Object's sample students (D36)


@pytest.fixture
def data_dir(tmp_path):
    """A private copy of the sample data, so tests may write freely. The student's calendar is the Calendar
    Object's (``<root>/calendar/<sid>/calendar.json``): the recommender keeps no calendar of its own (D36)."""
    dst = tmp_path / "data"
    shutil.copytree(SAMPLE_DATA, dst)
    shutil.copytree(DEFAULT_STUDENTS_DIR, dst / "students")  # same <root>/students layout as before
    shutil.copytree(CALENDAR_SAMPLES, dst / "calendar")
    return dst


class FileCalendarLink:
    """The Calendar Object over the test's calendar copy, re-read from disk on every load so a test can edit the
    file (standing in for a student's edit through the calendar API) and replan."""

    def __init__(self, calendar_dir: Path):
        from agent_gateway.bridge import CalendarLink
        from agent_gateway.calendar_tools import CalendarBundle
        self.bundle = CalendarBundle(students_dir=str(calendar_dir))
        self.link = CalendarLink(self.bundle)

    def load(self, student_id):
        self.bundle.service.store._calendars.pop(student_id, None)
        return self.link.load(student_id)

    def commit_plan(self, student_id, plan, now):
        self.bundle.service.store._calendars.pop(student_id, None)
        return self.link.commit_plan(student_id, plan, now)


def file_service(data_dir):
    """Create a fresh recommender for the test copy of the student files and calendar."""
    from recommendation_system.src.service import RecommendationService

    svc = RecommendationService(data_dir=str(data_dir), students_dir=str(data_dir / "students"),
                                calendar_students_dir=str(data_dir / "calendar"))
    svc.store.calendar_source = FileCalendarLink(data_dir / "calendar")
    return svc


USE_PG = os.getenv("REC_TEST_STORE", "").lower() == "pg"  # REC_TEST_STORE=pg runs this suite on Postgres


class FileSyncedPgStore:
    """Test adapter for REC_TEST_STORE=pg: the Postgres store, kept in step with the test's JSON copy. Tests edit
    the JSON files (edit_json) to set up a scenario; before each read, any file changed since it was last loaded
    is loaded into Postgres again. Engine writes go to Postgres only, as in production."""

    def __init__(self, data_dir: Path, url: str):
        from recommendation_system.src.pg_store import PgStore

        self.json, self.pg, self._seen = JSONStore(data_dir), PgStore(url), {}

    def _changed(self, files) -> bool:
        stamp = {str(f): f.stat().st_mtime_ns for f in files if f.exists()}
        changed = any(self._seen.get(k) != v for k, v in stamp.items())
        self._seen.update(stamp)
        return changed

    def _sync_kb(self) -> None:
        if self._changed(sorted(self.json.kb_dir.glob("*.json"))):
            self.pg.write_kb(self.json.load_kb())

    def _sync_student(self, sid: str) -> None:
        if self._changed(sorted(self.json.student_dir(sid).glob("*.json"))):
            self.pg.write_student(self.json.load_inputs(sid), origin="ingest")

    def load_kb(self):
        self._sync_kb()
        return self.pg.load_kb()

    def load_inputs(self, sid):
        self._sync_kb()
        self._sync_student(sid)
        return self.pg.load_inputs(sid)

    def load_student(self, sid):
        from recommendation_system.src.storage import with_calendar
        return with_calendar(self.load_inputs(sid), self.calendar_source, sid, self.mastery_source)

    def load_goals(self, sid):
        self._sync_student(sid)
        return self.pg.load_goals(sid)

    calendar_source = None
    mastery_source = None

    # Some tests check what the engine wrote by reading the JSON files. Each save goes to Postgres, is read back
    # from Postgres, and that read-back is written to the file, so those checks also prove the round trip.
    def _save(self, part: str, sid: str, value) -> None:
        from recommendation_system.src.storage import atomic_write_json
        getattr(self.pg, f"save_{part}")(sid, value)
        back = getattr(self.pg.load_inputs(sid), part)
        if back is not None:
            path = self.json.student_dir(sid) / f"{part}.json"
            atomic_write_json(path, back)
            self._seen[str(path)] = path.stat().st_mtime_ns

    def save_profile(self, sid, v): self._save("profile", sid, v)
    def save_preferences(self, sid, v): self._save("preferences", sid, v)
    def save_plans(self, sid, v): self._save("plans", sid, v)
    def save_goals(self, sid, v): self._save("goals", sid, v)
    def save_mastery(self, sid, v): self._save("mastery", sid, v)
    def save_skill_set(self, sid, v): self._save("skill_set", sid, v)

    def __getattr__(self, name):  # list_students, overlay, conninfo ...
        return getattr(self.pg, name)


@pytest.fixture(scope="session")
def _pg_dbs(tmp_path_factory):
    if not USE_PG:
        yield None
        return
    from backend.app.db.devdb import TestDatabases
    dbs = TestDatabases(tmp_path_factory.mktemp("pgdata"))
    yield dbs
    dbs.close()


@pytest.fixture
def store(data_dir, _pg_dbs):
    if not USE_PG:
        s = JSONStore(data_dir)
        s.calendar_source = FileCalendarLink(data_dir / "calendar")
        yield s
        return
    url = _pg_dbs.new()
    s = FileSyncedPgStore(data_dir, url)
    s.calendar_source = FileCalendarLink(data_dir / "calendar")
    yield s
    s.pg.close()
    _pg_dbs.drop(url)


@pytest.fixture
def engine(store):
    return RecommendationEngine(store)


@pytest.fixture
def student(store):
    return store.load_student("S1024")


def edit_json(path: Path, fn):
    data = json.loads(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------
# JSON result reports: test module -> results file (one separate file per module)
# --------------------------------------------------------------------------
RESULTS_DIR = Path(__file__).resolve().parent.parent / "test_results"
RESULT_FILES = {
    "test_kb_and_storage": "1_kb_and_storage_results.json",
    "test_gap_and_candidates": "2_gap_and_candidates_results.json",
    "test_scoring_and_weekly": "3_scoring_and_weekly_results.json",
    "test_solver_and_validator": "4_solver_and_validator_results.json",
    "test_replan": "5_replan_and_scenarios_results.json",
    "test_bugfixes": "6_bugfixes_results.json",
    "test_rulebook": "7_ug_rulebook_results.json",
}
_results: dict[str, list[dict]] = {}


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    module = Path(str(item.fspath)).stem
    if module not in RESULT_FILES:
        return
    if rep.when == "call" or (rep.when == "setup" and not rep.passed):
        cls = item.cls
        _results.setdefault(module, []).append({
            "group": cls.__name__ if cls else "module",
            "group_description": (cls.__doc__ or cls.__name__).strip() if cls
            else (item.module.__doc__ or "").strip() or None,
            "test": item.name,
            "description": (item.function.__doc__ or "").strip() or None,
            "outcome": rep.outcome,
            "duration_s": round(rep.duration, 3),
            "message": str(rep.longrepr).splitlines()[-1] if rep.failed else None,
        })


def pytest_sessionfinish(session, exitstatus):
    for module, rows in _results.items():
        groups: dict[str, dict] = {}
        for r in rows:
            g = groups.setdefault(r["group"], {"description": r["group_description"],
                                               "passed": 0, "failed": 0, "skipped": 0})
            g[r["outcome"]] += 1
        report = {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "module": f"recommendation_system/tests/{module}.py",
            "summary": {"total": len(rows),
                        "passed": sum(r["outcome"] == "passed" for r in rows),
                        "failed": sum(r["outcome"] == "failed" for r in rows),
                        "skipped": sum(r["outcome"] == "skipped" for r in rows)},
            "by_group": groups,
            "tests": rows,
        }
        RESULTS_DIR.mkdir(exist_ok=True)
        (RESULTS_DIR / RESULT_FILES[module]).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
