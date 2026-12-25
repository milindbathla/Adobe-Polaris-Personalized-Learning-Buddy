"""The read-only database session chat retrieval runs on.

The session switches to the NOLOGIN role ``kb_reader`` (migration 0007), which may only SELECT the retrieval views
and the derived search tables, and is read-only with a statement timeout. So nothing on the chat path can write,
whatever a tool or a model asks for (CLAUDE.md 2: the LLM never writes a store). Single user: there is no per-student
scoping; tools filter by the session's student themselves.
"""
from __future__ import annotations

import os
import threading
from typing import Any, Optional, Sequence

import psycopg
from psycopg.rows import dict_row

from orchestrator.kernel import turn_log

from . import config


class RetrievalUnavailable(RuntimeError):
    """No database configured or reachable; callers fall back to the pre-retrieval path."""


class KBReader:
    def __init__(self, url: str):
        self.url = url
        self._conn: Optional[psycopg.Connection] = None
        self._lock = threading.Lock()  # one connection, used by one turn at a time (the kernel's per-student lock)

    def conn(self) -> psycopg.Connection:
        """Also the ``store.conn()`` shape that ``backend.app.ingest.careers.search`` expects."""
        from recommendation_system.src.db_retry import connect_with_retry, usable
        if not usable(self._conn):  # closed, or broken by a dropped connection (RC8)
            try:
                c = connect_with_retry(lambda: psycopg.connect(self.url, autocommit=True, row_factory=dict_row))
            except psycopg.Error as e:
                raise RetrievalUnavailable(f"retrieval database unreachable: {type(e).__name__}") from e
            c.execute("SET ROLE kb_reader")
            c.execute("SET default_transaction_read_only = on")
            c.execute(f"SET statement_timeout = {int(config.get('db.statement_timeout_ms'))}")
            self._conn = c
        return self._conn

    def rows(self, sql: str, params: Sequence[Any] | dict[str, Any] = (), *, cap: Optional[int] = None
             ) -> tuple[list[dict[str, Any]], bool]:
        """Parameterised query -> (rows, truncated). Never more than the configured row cap."""
        cap = min(cap or config.get("db.row_cap"), config.get("db.row_cap"))
        with self._lock:
            try:
                cur = self.conn().execute(sql, params)
                got = cur.fetchmany(cap + 1)
            except Exception as e:
                # callers often catch this and carry on with an empty leg; the turn log is where it stays visible
                turn_log.event(f"DATABASE ERROR in retrieval: {type(e).__name__}",
                               {"error": str(e)[:500], "sql": " ".join(sql.split())[:1500]})
                raise
        return got[:cap], len(got) > cap

    def bulk(self, sql: str, params: Sequence[Any] = (), *, timeout_ms: int = 30000) -> list[dict[str, Any]]:
        """A one-off large read (filling an in-process cache), with its own timeout scoped to one read-only
        transaction; ordinary tool reads keep the short timeout and the row cap."""
        with self._lock:
            c = self.conn()
            try:
                with c.transaction():
                    c.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
                    return c.execute(sql, params).fetchall()
            except Exception as e:
                turn_log.event(f"DATABASE ERROR in retrieval (bulk read): {type(e).__name__}",
                               {"error": str(e)[:500], "sql": " ".join(sql.split())[:1500]})
                raise

    def scoped_rows(self, sql: str, student_id: str, *, cap: Optional[int] = None
                    ) -> tuple[list[str], list[dict[str, Any]], bool]:
        """A model-written query (text_sql.py), already checked, run as the role ``kb_sql`` (migration 0042) with
        ``app.student_id`` set, so the student.my_* views show this student only. The transaction is always rolled
        back: whatever the query did to the session (a setting, a role) is undone before the next query.
        -> (columns, rows, truncated)."""
        cap = min(cap or config.get("db.row_cap"), config.get("db.row_cap"))
        with self._lock:
            c = self.conn()
            try:
                with c.transaction(force_rollback=True):
                    c.execute("SET LOCAL ROLE kb_sql")
                    c.execute("SELECT set_config('app.student_id', %s, true)", (student_id,))
                    cur = c.execute(sql)  # type: ignore[arg-type]  no parameters: a '%' in a LIKE stays as written
                    cols = [d.name for d in cur.description or []]
                    got = cur.fetchmany(cap + 1)
            except Exception as e:
                turn_log.event(f"DATABASE ERROR in a model query: {type(e).__name__}",
                               {"error": str(e)[:500], "sql": " ".join(sql.split())[:1500]})
                raise
        return cols, got[:cap], len(got) > cap

    def close(self) -> None:
        if self._conn is not None and not self._conn.closed:
            self._conn.close()


def reader_from_env() -> KBReader:
    """``RETRIEVAL_DATABASE_URL``, else ``DATABASE_URL``. No local-server fallback here: the chat process must not
    start a database as a side effect."""
    import backend.app.db.database  # noqa: F401  (ensures .env is loaded)
    url = os.getenv("RETRIEVAL_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not url:
        raise RetrievalUnavailable("set DATABASE_URL (or RETRIEVAL_DATABASE_URL) to use ORCH_RETRIEVAL=1")
    return KBReader(url)
