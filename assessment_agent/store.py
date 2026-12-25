"""Postgres persistence for the assessment service (CLAUDE.md section 3; migration 0014, decision D33).

Tables (schema ``assessment``):

    engine_state   one row per student: BKT / Elo / mastery / calibration state (engine_to_dict)
    session        one assessment session (blueprint, pool, serve rule, result); attempts are separate rows
    attempt        one answered item (score, evidence weight, failure layer, the full attempt record)
    item           the item bank: validated and rejected items with validator verdicts
    job            background generation jobs

The student is the shared record (student.student): an engine_state row is what "registered with the assessment
engine" means now; there is no separate profile. Facts keep history through the tables' triggers (a save that
changes nothing writes nothing). The per-student lock is a Postgres advisory lock, so two processes (gateway and
orchestrator) cannot interleave one student's updates; inside a process it is re-entrant.
"""
from __future__ import annotations

import json
import re
import threading
from collections import defaultdict
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Optional

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .db import database_url
from .schemas import Item, item_from_dict

_SAFE_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
SESSION_COLUMNS = ("session_id", "student_id", "assessment_type", "status", "created_at", "finished_at")


def safe_id(value: str, what: str = "id") -> str:
    """Ids are keys in URLs and logs: refuse anything outside a small safe alphabet."""
    if not isinstance(value, str) or not _SAFE_ID.match(value) or value in (".", ".."):
        raise ValueError(f"invalid {what} {value!r}: use letters, digits and _ . : - (max 128)")
    return value


def _clean(v: Any) -> Any:
    return json.loads(json.dumps(v, default=str))


class AssessmentStore:
    def __init__(self, conninfo: "Optional[str | Callable[[], str]]" = None):
        """``conninfo``: a URL, a callable returning one (called on first use), or None for DATABASE_URL. It is
        resolved lazily, so a host that never calls the engine needs no database."""
        self._conninfo = conninfo
        self._local = threading.local()
        self._all: list[psycopg.Connection] = []
        self._locks: dict[str, threading.RLock] = defaultdict(threading.RLock)
        self._guard = threading.Lock()

    # ------------------------------------------------------------------ connections and locks
    @property
    def conninfo(self) -> str:
        if callable(self._conninfo):
            self._conninfo = self._conninfo()
        if self._conninfo is None:
            self._conninfo = database_url()
        return self._conninfo

    def conn(self) -> psycopg.Connection:
        c = getattr(self._local, "conn", None)
        if c is None or c.closed:
            from recommendation_system.src.db_retry import track
            c = psycopg.connect(self.conninfo, autocommit=True, row_factory=dict_row)
            self._local.conn = track(c)
            with self._guard:
                self._all.append(c)
        return c

    def close(self) -> None:
        with self._guard:
            for c in self._all:
                c.close()
            self._all.clear()

    @contextmanager
    def lock(self, key: str) -> Iterator[None]:
        """Per-student (or per-job) lock: one writer at a time per student, across processes."""
        with self._guard:
            rl = self._locks[key]
        with rl:
            depth = getattr(self._local, "depth", None)
            if depth is None:
                depth = self._local.depth = defaultdict(int)
            outer = depth[key] == 0
            if outer:
                self.conn().execute("SELECT pg_advisory_lock(hashtext(%s))", (f"assessment:{key}",))
            depth[key] += 1
            try:
                yield
            finally:
                depth[key] -= 1
                if outer:
                    self.conn().execute("SELECT pg_advisory_unlock(hashtext(%s))", (f"assessment:{key}",))

    # ------------------------------------------------------------------ students
    def in_shared_record(self, student_id: str) -> bool:
        return self.conn().execute("SELECT 1 FROM student.student WHERE student_id = %s AND invalid_at IS NULL",
                                   (student_id,)).fetchone() is not None

    def student_exists(self, student_id: str) -> bool:
        return self.load_engine_state(student_id) is not None

    def list_students(self) -> list[str]:
        return [r["student_id"] for r in self.conn().execute(
            "SELECT student_id FROM assessment.engine_state WHERE invalid_at IS NULL ORDER BY student_id")]

    def load_engine_state(self, student_id: str) -> Optional[dict[str, Any]]:
        r = self.conn().execute("SELECT state FROM assessment.engine_state WHERE student_id = %s AND "
                                "invalid_at IS NULL", (student_id,)).fetchone()
        return None if r is None else r["state"]

    def save_engine_state(self, student_id: str, state: dict[str, Any]) -> None:
        self.conn().execute(
            "INSERT INTO assessment.engine_state (student_id, state) VALUES (%s, %s) "
            "ON CONFLICT (student_id) DO UPDATE SET state = EXCLUDED.state, invalid_at = NULL",
            (safe_id(student_id, "student_id"), Jsonb(_clean(state))))

    # ------------------------------------------------------------------ evidence from other engines (D52)
    def external_evidence(self, source: str, evidence_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Already-applied rows of these ids, by evidence_id."""
        if not evidence_ids:
            return {}
        return {r["evidence_id"]: r for r in self.conn().execute(
            "SELECT * FROM assessment.external_evidence WHERE source = %s AND evidence_id = ANY(%s)",
            (source, list(evidence_ids)))}

    def insert_external_evidence(self, row: dict[str, Any]) -> None:
        cols = ("source", "evidence_id", "student_id", "skill_id", "y", "w", "bloom_level", "p_before", "p_after",
                "theta_before", "theta_after", "observed_at", "detail")
        self.conn().execute(
            f"INSERT INTO assessment.external_evidence ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
            tuple(Jsonb(row[c]) if c == "detail" else row[c] for c in cols))

    # ------------------------------------------------------------------ sessions and attempts
    def load_session(self, student_id: str, session_id: str) -> dict[str, Any]:
        c = self.conn()
        r = c.execute("SELECT doc FROM assessment.session WHERE session_id = %s AND student_id = %s AND "
                      "invalid_at IS NULL", (session_id, student_id)).fetchone()
        if r is None:
            raise FileNotFoundError(f"session {session_id!r} not found for student {student_id!r}")
        s = dict(r["doc"])
        s["attempts"] = [a["doc"] for a in c.execute(
            "SELECT doc FROM assessment.attempt WHERE session_id = %s AND invalid_at IS NULL ORDER BY seq",
            (session_id,))]
        return s

    def save_session(self, session: dict[str, Any]) -> None:
        """One transaction: the session row and any attempt that is new or changed (attempt_id is the
        idempotency key, so re-saving a session never duplicates an attempt)."""
        sid = safe_id(session["session_id"], "session_id")
        doc = _clean({k: v for k, v in session.items() if k != "attempts"})
        c = self.conn()
        with c.transaction():
            c.execute(
                "INSERT INTO assessment.session (session_id, student_id, assessment_type, status, doc, created_at, "
                "finished_at) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (session_id) DO UPDATE SET "
                "status = EXCLUDED.status, doc = EXCLUDED.doc, finished_at = EXCLUDED.finished_at, invalid_at = NULL",
                (sid, session["student_id"], session["assessment_type"], session["status"], Jsonb(doc),
                 session.get("created_at"), session.get("finished_at")))
            for a in session.get("attempts") or []:
                a = _clean(a)
                c.execute(
                    "INSERT INTO assessment.attempt (attempt_id, session_id, student_id, item_id, seq, score, "
                    "evidence_weight, failure_layer, doc) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (attempt_id) DO UPDATE SET score = EXCLUDED.score, "
                    "evidence_weight = EXCLUDED.evidence_weight, failure_layer = EXCLUDED.failure_layer, "
                    "doc = EXCLUDED.doc",
                    (a["attempt_id"], sid, session["student_id"], a["item_id"], a["seq"],
                     min(1.0, max(0.0, float(a.get("score") or 0))), min(1.0, max(0.0, float(a.get("evidence_weight")
                                                                                              or 0))),
                     a.get("failure_layer") or "", Jsonb(a)))

    def list_sessions(self, student_id: str) -> list[dict[str, Any]]:
        rows = self.conn().execute(
            "SELECT doc FROM assessment.session WHERE student_id = %s AND invalid_at IS NULL "
            "ORDER BY created_at, session_id", (student_id,)).fetchall()
        return [{k: r["doc"].get(k) for k in ("session_id", "assessment_type", "status", "created_at",
                                              "finished_at", "items_served", "stop_reason")} for r in rows]

    # ------------------------------------------------------------------ item bank
    def save_item(self, item: Item) -> None:
        d = _clean(item.to_dict())
        cell = item.cell or {}
        self.conn().execute(
            "INSERT INTO assessment.item (item_id, status, format, skill_primary, skill_secondary, bloom_level, "
            "course_code, topic, student_id, assessment_type, doc) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
            "%s) ON CONFLICT (item_id) DO UPDATE SET status = EXCLUDED.status, format = EXCLUDED.format, "
            "skill_primary = EXCLUDED.skill_primary, skill_secondary = EXCLUDED.skill_secondary, "
            "bloom_level = EXCLUDED.bloom_level, course_code = EXCLUDED.course_code, topic = EXCLUDED.topic, "
            "doc = EXCLUDED.doc, invalid_at = NULL",
            (safe_id(item.item_id, "item_id"), item.status, item.format, item.skill_primary, item.skill_secondary,
             item.bloom_level, item.course_code or "", item.topic_matched or item.topic or "",
             cell.get("student_id"), cell.get("assessment_type"), Jsonb(d)))

    def load_item(self, item_id: str) -> Item:
        r = self.conn().execute("SELECT doc FROM assessment.item WHERE item_id = %s AND invalid_at IS NULL",
                                (item_id,)).fetchone()
        if r is None:
            raise FileNotFoundError(f"item {item_id!r} not in the bank")
        return item_from_dict(r["doc"])

    def iter_items(self, student_id: Optional[str] = None, status: Optional[str] = None) -> Iterator[Item]:
        where, args = ["invalid_at IS NULL"], []
        if student_id:
            where.append("student_id = %s")
            args.append(student_id)
        if status:
            where.append("status = %s")
            args.append(status)
        for r in self.conn().execute(f"SELECT doc FROM assessment.item WHERE {' AND '.join(where)} "
                                     "ORDER BY item_id", args):
            yield item_from_dict(r["doc"])

    # ------------------------------------------------------------------ jobs
    def save_job(self, job: dict[str, Any]) -> None:
        self.conn().execute(
            "INSERT INTO assessment.job (job_id, student_id, status, doc) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (job_id) DO UPDATE SET status = EXCLUDED.status, doc = EXCLUDED.doc, updated_at = now()",
            (safe_id(job["job_id"], "job_id"), job.get("student_id"), job.get("status") or "queued",
             Jsonb(_clean(job))))

    def load_job(self, job_id: str) -> dict[str, Any]:
        r = self.conn().execute("SELECT doc FROM assessment.job WHERE job_id = %s", (job_id,)).fetchone()
        if r is None:
            raise FileNotFoundError(f"job {job_id!r} not found")
        return r["doc"]
