"""Where the database is.

``DATABASE_URL`` (see .env.example) wins. Without it, development and tests use a local Postgres started from
the ``pgserver`` package (binaries inside the venv, data under ``out/pgdata``), so nothing needs Docker or a
system install. Compose sets ``DATABASE_URL`` to its ``db`` service.
"""
from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DEV_PGDATA = REPO / "out" / "pgdata"
DEV_DBNAME = "buddy"


try:  # the repository's one .env (D53); a variable already set, even empty, wins
    import envfile
except ImportError:  # imported without the repository root on sys.path
    import sys
    sys.path.insert(0, str(REPO))
    import envfile

envfile.load()


def database_url() -> str:
    envfile.load()
    url = os.getenv("DATABASE_URL")
    if url:
        return url
    from .devdb import dev_server

    return dev_server().database(DEV_DBNAME)


def kb_database_url() -> str:
    """Where the global reference data (kb.rule, kb.offering, kb.academic_event, kb.competitive_exam; D35) is read.
    ``KB_DATABASE_URL`` wins, so tests and hosts can point the readers at a database without also switching the
    recommender to its Postgres store (which ``DATABASE_URL`` does); otherwise the same database as everything else."""
    envfile.load()
    return os.getenv("KB_DATABASE_URL") or database_url()


def local_database_url() -> str:
    """The local Postgres database URL (used by Adminer on host port 5433 and by db_access sync)."""
    envfile.load()
    return os.getenv("LOCAL_DATABASE_URL") or "postgresql://buddy@127.0.0.1:5433/buddy"

