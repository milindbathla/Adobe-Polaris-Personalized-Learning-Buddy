"""Postgres fixtures: one local server per test session (pgserver, Unix socket only), one migrated template, and a
fresh database cloned from it for every test."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.app.db.devdb import TestDatabases  # noqa: E402
from recommendation_system.src.pg_store import PgStore  # noqa: E402


@pytest.fixture(scope="session")
def pg_databases(tmp_path_factory):
    dbs = TestDatabases(tmp_path_factory.mktemp("pgdata"))
    yield dbs
    dbs.close()


@pytest.fixture
def db_url(pg_databases):
    url = pg_databases.new()
    yield url
    pg_databases.drop(url)


@pytest.fixture
def pg(db_url):
    s = PgStore(db_url)
    yield s
    s.close()


@pytest.fixture
def seeded(pg):
    """KB + the S1024 sample (the student the engine tests use) + the Data Source 1 seeds for the others."""
    from backend.app.seed import recommender as L
    from recommendation_system.src.storage import DEFAULT_STUDENTS_DIR

    L.load_kb(pg)
    L.load_students(pg)
    L.load_students(pg, students_dir=DEFAULT_STUDENTS_DIR)
    return pg
