"""A local Postgres for development and tests, from the ``pgserver`` package (no Docker, no outbound calls:
the binaries ship inside the wheel). It listens on a Unix socket only.

    python -m backend.app.db.devdb            # start (or reuse) the dev server and print DATABASE_URL

Tests use ``TestDatabases``: one server per test session, one migrated template database, and a fresh copy of
the template per test (``CREATE DATABASE ... TEMPLATE``, a file copy, so it is fast). Where ``pgserver`` has no
wheel (Windows, Python 3.13), set ``TEST_DATABASE_URL`` to a superuser URL of a throwaway server, such as the
compose ``db`` service; the per-test databases are then created there (CLAUDE.md section 3).
"""
from __future__ import annotations

import os
import re
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import psycopg

from .database import DEV_DBNAME, DEV_PGDATA


class DevServer:
    def __init__(self, pgdata: Path):
        import pgserver  # dev / test dependency only

        pgdata.mkdir(parents=True, exist_ok=True)
        self._srv = pgserver.get_server(str(pgdata), cleanup_mode=None)
        self.base_uri = self._srv.get_uri()  # postgresql://postgres:@/postgres?host=<socket dir>

    def uri(self, dbname: str) -> str:
        return re.sub(r"/postgres\?", f"/{dbname}?", self.base_uri, count=1)

    def database(self, dbname: str, template: Optional[str] = None) -> str:
        """Create ``dbname`` if missing; returns its URI."""
        with psycopg.connect(self.base_uri, autocommit=True) as c:
            if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)).fetchone():
                tpl = f" TEMPLATE {_ident(template)}" if template else ""
                c.execute(f"CREATE DATABASE {_ident(dbname)}{tpl}")
        return self.uri(dbname)

    def drop(self, dbname: str) -> None:
        with psycopg.connect(self.base_uri, autocommit=True) as c:
            c.execute(f"DROP DATABASE IF EXISTS {_ident(dbname)} WITH (FORCE)")


class UrlServer(DevServer):
    """An existing server reached by URL (for example the compose ``db`` service): same interface as DevServer."""

    def __init__(self, url: str):  # noqa: super().__init__ starts pgserver, which is exactly what this avoids
        self.base_uri = url

    def uri(self, dbname: str) -> str:
        return urlunsplit(urlsplit(self.base_uri)._replace(path="/" + dbname))


def _ident(name: str) -> str:
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", name):
        raise ValueError(f"bad database name {name!r}")
    return name


_dev: Optional[DevServer] = None


def dev_server(pgdata: Path = DEV_PGDATA) -> DevServer:
    global _dev
    if _dev is None:
        _dev = DevServer(pgdata)
    return _dev


class TestDatabases:
    """Per-test databases cloned from a migrated template."""

    __test__ = False  # not a pytest class

    def __init__(self, pgdata: Path):
        from .migrate import migrate

        url = os.getenv("TEST_DATABASE_URL")
        self.server = UrlServer(url) if url else DevServer(pgdata)
        self.template = "tpl_" + uuid.uuid4().hex[:12]
        migrate(self.server.database(self.template))
        with psycopg.connect(self.server.base_uri, autocommit=True) as c:  # a template must have no sessions
            c.execute(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{self.template}'")
        self._made: list[str] = []

    def new(self) -> str:
        name = "t_" + uuid.uuid4().hex[:12]
        self._made.append(name)
        return self.server.database(name, template=self.template)

    def drop(self, uri: str) -> None:
        m = re.search(r"/([a-z_][a-z0-9_]*)(?:\?|$)", uri)  # pgserver URIs carry ?host=..., plain URLs end there
        if m:
            self.server.drop(m.group(1))

    def close(self) -> None:
        for n in self._made:
            self.server.drop(n)
        self.server.drop(self.template)


class SeededDatabases(TestDatabases):
    """Per-test databases cloned from a template that holds every seed (``make reset``); a clone takes about a
    second. ``read_only()`` is one shared clone for tests that only read.

    On a server reached by URL (TEST_DATABASE_URL, the local compose Postgres) the template is the persistent
    ``seed`` snapshot (backend/app/db/snapshot.py, D60): built once, reused by every later test run while its inputs
    (migrations, seed files, workbooks, loader code) are unchanged, and never dropped here. Without such a server
    (pgserver) the reset runs once per test process, as before."""

    __test__ = False

    def __init__(self, pgdata: Path):
        super().__init__(pgdata)
        self._persistent = isinstance(self.server, UrlServer)
        if self._persistent:
            from . import snapshot
            self.seeded = snapshot.ensure("seed", self.server.base_uri, quiet=False)
        else:
            from .reset import reset
            self.seeded = "seed_" + uuid.uuid4().hex[:12]
            reset(self.server.database(self.seeded, template=self.template))
            self._drain(self.seeded)
        self._ro: Optional[str] = None

    def _drain(self, name: str) -> None:
        with psycopg.connect(self.server.base_uri, autocommit=True) as c:  # a template must have no sessions
            c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (name,))

    def new_seeded(self) -> str:
        name = "s_" + uuid.uuid4().hex[:12]
        self._made.append(name)
        return self.server.database(name, template=self.seeded)

    def read_only(self) -> str:
        if self._ro is None:
            self._ro = self.new_seeded()
        return self._ro

    def close(self) -> None:
        super().close()
        if not self._persistent:  # the persistent snapshot outlives the test run (that is its point)
            self.server.drop(self.seeded)


_seeded: Optional[SeededDatabases] = None


def shared_seeded(pgdata: Path) -> SeededDatabases:
    """One seeded template per test process, shared by every test directory's fixtures."""
    global _seeded
    if _seeded is None:
        _seeded = SeededDatabases(pgdata)
    return _seeded


def close_shared_seeded() -> None:
    global _seeded
    if _seeded is not None:
        _seeded.close()
        _seeded = None


if __name__ == "__main__":
    from .migrate import migrate

    url = dev_server().database(DEV_DBNAME)
    migrate(url)
    print(url)
