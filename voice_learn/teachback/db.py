"""Teach-back store in Postgres (TEACHBACK_DATABASE_DESIGN_updated.md). Postgres is the single store (CLAUDE.md
section 3); there is no local copy.

  kb.nptel_lecture_rubric, kb.nptel_lecture_skill   lecture content, the same for every student (0022, D51)
  teachback.session, turn, turn_result, lecture_status, mastery_push   student activity (0021)

The connection is ``TEACHBACK_DATABASE_URL``, else ``DATABASE_URL``, with ``search_path`` set to ``teachback``, so
the student-activity queries name their tables unqualified; the kb tables are always schema-qualified. ``conn()`` returns a small wrapper that accepts the ``?`` placeholders the
session code uses and returns rows as dicts. jsonb columns come back as Python values and timestamps as UTC ISO
strings (``YYYY-MM-DDTHH:MM:SSZ``), which is what the session code compares. Rubric and lecture-status versions are
kept by the history trigger (``admin.enable_history``), which bumps ``version`` on every real change.
"""
import json
import os
import re
import threading
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

_lock = threading.RLock()
_raw: psycopg.Connection | None = None
JSON_COLS = {"gist_phrasings", "opening_variants", "core_points", "causal_links", "misconceptions",
             "textbook_definitions", "transfer_questions", "skill_weights", "build_report", "extra"}
RUBRIC_COLS = ("course_id", "lecture_number", "lecture_title", "course_title", "status", "source_kind", "core_gist",
               "gist_phrasings", "opening_question", "opening_variants", "core_points", "causal_links",
               "misconceptions", "textbook_definitions", "transfer_questions", "skill_weights", "rho", "max_turns",
               "max_asks", "max_off_topic_streak", "source_hash", "build_report", "generated_by", "source_type",
               "source_url", "origin", "extra")
_PLACEHOLDER = re.compile(r"\?")


def url() -> str:
    u = os.environ.get("TEACHBACK_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not u:
        raise RuntimeError("set TEACHBACK_DATABASE_URL or DATABASE_URL: teach-back data lives in Postgres "
                           "(schema teachback, migration 0021)")
    return u


def _out(v):
    if isinstance(v, datetime):
        return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return v


def _row(r: dict | None) -> dict | None:
    return None if r is None else {k: _out(v) for k, v in r.items()}


class _Result:
    def __init__(self, cur: psycopg.Cursor):
        self._cur = cur

    def fetchall(self) -> list[dict]:
        return [_row(r) for r in self._cur.fetchall()] if self._cur.description else []

    def fetchone(self) -> dict | None:
        return _row(self._cur.fetchone()) if self._cur.description else None


class _Conn:
    """The subset of a DB-API connection the teach-back code uses, over one psycopg connection. Statements run in
    one transaction until ``commit()``, as they did on SQLite."""

    def __init__(self, raw: psycopg.Connection):
        self.raw = raw

    def execute(self, sql: str, args=()) -> _Result:
        return _Result(self.raw.execute(_PLACEHOLDER.sub("%s", sql), tuple(args)))

    def executemany(self, sql: str, rows) -> None:
        with self.raw.cursor() as cur:
            cur.executemany(_PLACEHOLDER.sub("%s", sql), [tuple(r) for r in rows])

    def commit(self) -> None:
        self.raw.commit()

    def rollback(self) -> None:
        self.raw.rollback()


def conn() -> _Conn:
    global _raw
    with _lock:
        if _raw is None or _raw.closed:
            _raw = psycopg.connect(url(), row_factory=dict_row, options="-c search_path=teachback,public")
        elif _raw.info.transaction_status == psycopg.pq.TransactionStatus.INERROR:
            _raw.rollback()  # a failed statement must not block the next call
        return _Conn(_raw)


def jload(v):
    """A jsonb value as stored: already decoded by psycopg. Strings that hold JSON (old exports) are decoded."""
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def read(sql: str, args=()) -> list[dict]:
    """Rows of one read. A read that opened its own transaction ends it at once, so no connection sits idle inside
    one; a read inside a caller's write transaction leaves that transaction (and its uncommitted writes) alone."""
    with _lock:
        c = conn()
        owned = c.raw.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
        try:
            return c.execute(sql, args).fetchall()
        finally:
            if owned:
                c.rollback()


def get_rubric(course_id: str, lecture_number: int) -> dict | None:
    rows = read("SELECT * FROM kb.nptel_lecture_rubric WHERE course_id = ? AND lecture_number = ? "
                "AND invalid_at IS NULL", (course_id, lecture_number))
    return rows[0] if rows else None


def list_rubrics() -> list[dict]:
    return read("SELECT * FROM kb.nptel_lecture_rubric WHERE invalid_at IS NULL ORDER BY course_id, lecture_number")


def save_rubric(row: dict) -> int:
    """Insert, or update the current row (the history trigger keeps the old version in
    kb.nptel_lecture_rubric_history and bumps ``version``). Returns the version now stored."""
    data = {k: (Jsonb(row[k]) if k in JSON_COLS else row[k]) for k in RUBRIC_COLS if k in row}
    cols = list(data)
    upd = [c for c in cols if c not in ("course_id", "lecture_number")]
    sql = (f"INSERT INTO kb.nptel_lecture_rubric ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
           f"ON CONFLICT (course_id, lecture_number) DO UPDATE SET "
           + ", ".join(f"{c} = excluded.{c}" for c in upd) + ", invalid_at = NULL RETURNING version")
    with _lock:
        c = conn()
        try:
            v = c.raw.execute(sql, tuple(data.values())).fetchone()["version"]
            c.commit()
        except Exception:
            c.rollback()
            raise
        return v


def lecture_skills(course_id: str, lecture_number: int) -> list[dict]:
    """The lecture's stored skills (an admin's rows if there are any, else the computed ones)."""
    rows = read("SELECT skill_id, nptel_skill_label AS label, coverage_weight AS weight, mapping_source, score, "
                "topic_id, origin FROM kb.nptel_lecture_skill WHERE course_id = ? AND lecture_number = ? "
                "ORDER BY coverage_weight DESC, skill_id", (course_id, lecture_number))
    admin = [r for r in rows if r["origin"] == "admin"]
    return admin or rows


def save_lecture_skills(course_id: str, lecture_number: int, skills: list[dict]) -> list[dict]:
    """Replace the lecture's computed skill rows (derived: no history). A lecture an admin has mapped keeps the
    admin's rows and gets no computed ones. Returns the rows now in effect."""
    with _lock:
        c = conn()
        try:
            admin = c.execute("SELECT 1 FROM kb.nptel_lecture_skill WHERE course_id = ? AND lecture_number = ? "
                              "AND origin = 'admin' LIMIT 1", (course_id, lecture_number)).fetchall()
            if not admin:
                c.execute("DELETE FROM kb.nptel_lecture_skill WHERE course_id = ? AND lecture_number = ?",
                          (course_id, lecture_number))
                c.executemany(
                    "INSERT INTO kb.nptel_lecture_skill (course_id, lecture_number, skill_id, topic_id, "
                    "nptel_skill_label, coverage_weight, mapping_source, score) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [(course_id, lecture_number, s["skill_id"], s.get("topic_id"), s["label"], s["weight"],
                      s["mapping_source"], s.get("score")) for s in skills])
            c.commit()
        except Exception:
            c.rollback()
            raise
    return lecture_skills(course_id, lecture_number)
