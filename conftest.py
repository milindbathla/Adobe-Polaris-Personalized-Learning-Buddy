"""Repository-wide test fixtures: one seeded Postgres template per test run (``make reset`` once), shared by the
orchestrator, gateway and assessment suites (D33). Needs TEST_DATABASE_URL (or pgserver); a test that asks for a
seeded database is skipped without one."""
from __future__ import annotations

import os

import pytest

# Tests never touch a real database or call the embedding provider (CLAUDE.md 3: a throwaway Postgres per run).
# .env points DATABASE_URL at the working local database (D63), and the recommender, the orchestrator's memory and
# database_url() fall back to it when a caller names none; set before any engine module loads .env (envfile keeps a
# variable already set, even empty). Tests that need a database get one from TEST_DATABASE_URL's server (the
# snapshots / per-test copies) or set DATABASE_URL themselves with monkeypatch.
for _var in ("DATABASE_URL", "RETRIEVAL_DATABASE_URL", "ASSESSMENT_DATABASE_URL", "EMBEDDING_API_KEY", "ONBOARDING_OCR"):
    os.environ[_var] = ""

# No outbound model call from the test suite (CLAUDE.md 2). Only the opt-in live run (ORCH_LIVE_LLM=1,
# orchestrator/tests/test_live_llm.py) keeps the keys. Blank keys make every component take its offline path (the
# calendar agent picked the LLM path whenever .env had a key); the litellm patch below catches anything that still
# tries. Set before any module loads .env (envfile keeps a variable already set, even empty).
LIVE_LLM = os.getenv("ORCH_LIVE_LLM") == "1"
LLM_KEY_VARS = ("LLM_API_KEY", "LLM_API_KEYS", "LLM_VALIDATOR_API_KEYS", "GEMINI_API_KEY", "OPENROUTER_API_KEY",
                "VELONA_API_KEY", "velona", "CALENDAR_AGENT_LLM_KEY", "MISTRAL_API_KEY", "OXR_API_KEY")
if not LIVE_LLM:
    for _var in LLM_KEY_VARS:
        os.environ[_var] = ""


class OutboundLLMCall(RuntimeError):
    """Raised by the offline suite's litellm stand-ins: a test reached for a real model."""


@pytest.fixture(scope="session", autouse=True)
def no_outbound_llm():
    if LIVE_LLM:
        yield
        return
    try:
        import litellm
    except ImportError:
        yield
        return

    def _refuse(*a, **k):
        raise OutboundLLMCall("the offline test suite may not call a model (set ORCH_LIVE_LLM=1 for live runs)")

    async def _arefuse(*a, **k):
        _refuse()

    names = ("completion", "acompletion", "embedding", "aembedding")
    saved = {n: getattr(litellm, n) for n in names if hasattr(litellm, n)}
    for n in saved:
        setattr(litellm, n, _arefuse if n.startswith("a") else _refuse)
    try:
        yield
    finally:
        for n, f in saved.items():
            setattr(litellm, n, f)


# Known failures, each with a reason (tests_quarantine.txt). They run as strict xfail: a new failure elsewhere
# fails the suite, and a quarantined test that starts passing fails too, so the list can only shrink.
def _quarantine() -> dict[str, str]:
    from pathlib import Path
    f = Path(__file__).resolve().parent / "tests_quarantine.txt"
    out: dict[str, str] = {}
    if f.exists():
        for ln in f.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                node, _, why = ln.partition(" # ")
                out[node.strip()] = why.strip() or "quarantined"
    return out


def pytest_collection_modifyitems(config, items):
    q = _quarantine()
    if not q:
        return
    for it in items:
        node = it.nodeid.replace("\\", "/")
        why = q.get(node)
        if why:
            it.add_marker(pytest.mark.xfail(strict=True, reason=f"quarantined: {why}"))


@pytest.fixture(scope="session", autouse=True)
def private_calendar_samples(tmp_path_factory):
    """Every test run writes calendars into a private copy of data/student_state/samples/calendar.

    A RecommendationService or CalendarBundle built without an explicit calendar directory falls back to the
    Calendar Object's default, the shipped sample files. Tests did that (the gateway, assessment and backend
    fixtures), so a run left study blocks in the repository and the next run failed with "Active event ... already
    exists". Only the Calendar Object's module default is redirected: it applies when no directory is given, so a
    test that passes its own is unaffected. (CALENDAR_STUDENTS_DIR is not used: CalendarBundle prefers it even
    over a test's own data_dir, which made every harness share one calendar.)"""
    import shutil
    from pathlib import Path

    src = Path(__file__).resolve().parent / "data" / "student_state" / "samples" / "calendar"
    dst = tmp_path_factory.mktemp("calendar_samples") / "calendar"
    shutil.copytree(src, dst)
    patched = None
    try:
        from agent_gateway.calendar_tools import load_calendar_package
        js = load_calendar_package().json_store
        patched, js.DEFAULT_STUDENTS_DIR = (js, js.DEFAULT_STUDENTS_DIR), dst
    except Exception as e:  # noqa: BLE001  no calendar package: nothing to redirect
        print(f"\n[private_calendar_samples] calendar module default not patched: {type(e).__name__}: {e}")
    try:
        yield dst
    finally:
        if patched:
            patched[0].DEFAULT_STUDENTS_DIR = patched[1]


@pytest.fixture(scope="session", autouse=True)
def kb_reference_db(tmp_path_factory):
    """The global reference data every engine reads from kb (rulebook, academic calendar, exams, offerings; D35),
    in one migrated database per run, exposed through KB_DATABASE_URL. That variable only points the kb readers
    there: it does not switch the recommender to its Postgres store (DATABASE_URL does). Without a test server the
    variable is left unset, so tests that need the rulebook fail loudly with RulebookUnavailable."""
    import os
    if os.getenv("KB_DATABASE_URL"):
        yield os.environ["KB_DATABASE_URL"]
        return
    try:
        from backend.app.db.devdb import TestDatabases
        from backend.app.ingest import reference as RF
        from recommendation_system.src.pg_store import PgStore
        dbs = TestDatabases(tmp_path_factory.mktemp("kbref"))
    except Exception as e:  # noqa: BLE001  no Postgres for tests (set TEST_DATABASE_URL)
        print(f"\n[kb_reference_db] no test Postgres, kb readers have no database: {type(e).__name__}: {e}")
        yield None
        return
    url = dbs.new()
    store = PgStore(url)
    try:
        RF.load_all(store)
    finally:
        store.close()
    os.environ["KB_DATABASE_URL"] = url
    try:
        yield url
    finally:
        os.environ.pop("KB_DATABASE_URL", None)
        dbs.close()


@pytest.fixture(scope="session")
def seeded_dbs(tmp_path_factory):
    try:
        from backend.app.db.devdb import shared_seeded
        dbs = shared_seeded(tmp_path_factory.mktemp("seeded"))
    except Exception as e:  # noqa: BLE001  no server: database-backed tests skip
        pytest.skip(f"no test Postgres (set TEST_DATABASE_URL): {type(e).__name__}: {e}")
    yield dbs
    from backend.app.db.devdb import close_shared_seeded
    close_shared_seeded()


@pytest.fixture(scope="session")
def seeded_ro_url(seeded_dbs) -> str:
    """A seeded database shared by tests that only read it."""
    return seeded_dbs.read_only()


@pytest.fixture
def seeded_db_url(seeded_dbs):
    """A fresh seeded database for a test that writes."""
    url = seeded_dbs.new_seeded()
    yield url
    seeded_dbs.drop(url)
