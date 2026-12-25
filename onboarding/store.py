"""The `onboarding` schema (migration 0015): sessions, answers, uploads, evidence claims, audit rows, events.

Every write is idempotent: answers and events by idempotency key, claims by their deterministic id, uploads by
(session, kind, file hash). Answers and claims are bi-temporal: an edit sets ``invalid_at`` and inserts a new row.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Iterable, Optional

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .models import Answer, EvidenceClaim


class OnboardingStore:
    def __init__(self, conninfo: str):
        self.conninfo = conninfo
        self._c: Optional[psycopg.Connection] = None

    def conn(self) -> psycopg.Connection:
        if self._c is None or self._c.closed:
            self._c = psycopg.connect(self.conninfo, autocommit=True, row_factory=dict_row)
        return self._c

    def close(self) -> None:
        if self._c is not None and not self._c.closed:
            self._c.close()

    # ---------------------------------------------------------------- sessions
    def create_session(self, session_id: str, student_id: Optional[str], now: datetime) -> dict[str, Any]:
        c = self.conn()
        c.execute("INSERT INTO onboarding.session (session_id, student_id, created_at, updated_at) "
                  "VALUES (%s, %s, %s, %s) ON CONFLICT (session_id) DO NOTHING", (session_id, student_id, now, now))
        return self.session(session_id)

    def session(self, session_id: str) -> Optional[dict[str, Any]]:
        return self.conn().execute("SELECT * FROM onboarding.session WHERE session_id = %s AND invalid_at IS NULL",
                                   (session_id,)).fetchone()

    def save_session(self, session_id: str, now: datetime, **fields: Any) -> None:
        allowed = {"student_id", "status", "current_step", "consent", "state"}
        sets, args = [], []
        for k, v in fields.items():
            if k not in allowed:
                raise ValueError(k)
            sets.append(f"{k} = %s")
            args.append(Jsonb(v) if k in ("consent", "state") else v)
        sets.append("updated_at = %s")
        args.append(now)
        self.conn().execute(f"UPDATE onboarding.session SET {', '.join(sets)} WHERE session_id = %s",
                            (*args, session_id))

    # ---------------------------------------------------------------- answers
    def put_answer(self, session_id: str, a: Answer, key: str, now: datetime) -> bool:
        """False when this idempotency key was already stored (nothing changes)."""
        c = self.conn()
        with c.transaction():
            if c.execute("SELECT 1 FROM onboarding.answer WHERE idempotency_key = %s", (key,)).fetchone():
                return False
            c.execute("UPDATE onboarding.answer SET invalid_at = %s WHERE session_id = %s AND question_id = %s "
                      "AND invalid_at IS NULL", (now, session_id, a.question_id))
            c.execute("INSERT INTO onboarding.answer (session_id, question_id, selected, other_text, value, flags, "
                      "resolved, idempotency_key, answered_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                      (session_id, a.question_id, Jsonb(a.selected), a.other_text, Jsonb(a.value), Jsonb(a.flags),
                       Jsonb(a.resolved), key, now))
        return True

    def set_resolved(self, session_id: str, question_id: str, resolved: dict[str, Any]) -> None:
        self.conn().execute("UPDATE onboarding.answer SET resolved = %s WHERE session_id = %s AND question_id = %s "
                            "AND invalid_at IS NULL", (Jsonb(resolved), session_id, question_id))

    def live_answers(self, session_id: str) -> list[Answer]:
        rows = self.conn().execute(
            "SELECT question_id, selected, other_text, value, flags, resolved FROM onboarding.answer "
            "WHERE session_id = %s AND invalid_at IS NULL ORDER BY answered_at, answer_id", (session_id,)).fetchall()
        return [Answer(question_id=r["question_id"], selected=r["selected"] or [], other_text=r["other_text"],
                       value=r["value"], flags=r["flags"] or [], resolved=r["resolved"] or {}) for r in rows]

    def invalidate_answers(self, session_id: str, question_ids: Iterable[str], now: datetime) -> int:
        ids = list(question_ids)
        if not ids:
            return 0
        cur = self.conn().execute("UPDATE onboarding.answer SET invalid_at = %s WHERE session_id = %s AND "
                                  "question_id = ANY(%s) AND invalid_at IS NULL", (now, session_id, ids))
        return cur.rowcount

    # ---------------------------------------------------------------- uploads
    def put_upload(self, upload_id: str, session_id: str, kind: str, sha: str, ext: str, size: int, status: str,
                   extraction: dict[str, Any], redactions: dict[str, int], now: datetime) -> str:
        """Returns the upload id; the same file uploaded again for the same session and kind keeps its first id."""
        c = self.conn()
        row = c.execute("SELECT upload_id FROM onboarding.upload WHERE session_id = %s AND kind = %s AND "
                        "file_sha256 = %s", (session_id, kind, sha)).fetchone()
        if row:
            c.execute("UPDATE onboarding.upload SET invalid_at = NULL WHERE upload_id = %s", (row["upload_id"],))
            return row["upload_id"]
        with c.transaction():
            c.execute("UPDATE onboarding.upload SET invalid_at = %s WHERE session_id = %s AND kind = %s AND "
                      "invalid_at IS NULL", (now, session_id, kind))
            c.execute("INSERT INTO onboarding.upload (upload_id, session_id, kind, file_sha256, file_ext, byte_size, "
                      "status, extraction, redactions, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                      (upload_id, session_id, kind, sha, ext, size, status, Jsonb(extraction), Jsonb(redactions), now))
        return upload_id

    def upload(self, upload_id: str) -> Optional[dict[str, Any]]:
        return self.conn().execute("SELECT * FROM onboarding.upload WHERE upload_id = %s", (upload_id,)).fetchone()

    # ---------------------------------------------------------------- evidence claims
    def replace_claims(self, session_id: str, claims: list[EvidenceClaim], now: datetime) -> dict[str, int]:
        c = self.conn()
        counts = {"inserted": 0, "updated": 0, "unchanged": 0, "invalidated": 0}
        with c.transaction():
            live = {r["claim_id"]: r for r in c.execute(
                "SELECT * FROM onboarding.evidence_claim WHERE session_id = %s", (session_id,))}
            keep = set()
            for cl in claims:
                keep.add(cl.claim_id)
                row = (cl.skill_id, cl.branch, cl.source_kind, cl.label, cl.score, cl.self_confidence, cl.source_ref,
                       cl.independence_group, Jsonb(cl.detail), cl.evidence_strength)
                old = live.get(cl.claim_id)
                if old is None:
                    c.execute("INSERT INTO onboarding.evidence_claim (claim_id, session_id, skill_id, branch, "
                              "source_kind, label, score, self_confidence, source_ref, independence_group, detail, "
                              "evidence_strength, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                              "%s, %s)", (cl.claim_id, session_id, *row, now))
                    counts["inserted"] += 1
                    continue
                same = (old["invalid_at"] is None and old["label"] == cl.label and old["score"] == cl.score
                        and old["self_confidence"] == cl.self_confidence
                        and json.dumps(old["detail"], sort_keys=True) == json.dumps(cl.detail, sort_keys=True))
                if same:
                    counts["unchanged"] += 1
                    continue
                c.execute("UPDATE onboarding.evidence_claim SET skill_id = %s, branch = %s, source_kind = %s, "
                          "label = %s, score = %s, self_confidence = %s, source_ref = %s, independence_group = %s, "
                          "detail = %s, evidence_strength = %s, invalid_at = NULL WHERE claim_id = %s",
                          (*row, cl.claim_id))
                counts["updated"] += 1
            for cid, old in live.items():
                if cid not in keep and old["invalid_at"] is None:
                    c.execute("UPDATE onboarding.evidence_claim SET invalid_at = %s WHERE claim_id = %s", (now, cid))
                    counts["invalidated"] += 1
        return counts

    # ---------------------------------------------------------------- reports (handoff to Personalize)
    def put_report(self, report: dict[str, Any], session_id: str, now: datetime) -> int:
        """Store a committed report; returns its version. The same content again keeps the existing version."""
        c = self.conn()
        aid = report["assessment_id"]
        with c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (aid,))
            last = c.execute("SELECT assessment_version, report FROM onboarding.report WHERE assessment_id = %s "
                             "ORDER BY assessment_version DESC LIMIT 1", (aid,)).fetchone()
            body = {k: v for k, v in report.items() if k != "assessment_version"}
            if last and {k: v for k, v in last["report"].items() if k != "assessment_version"} == \
                    json.loads(json.dumps(body, default=str)):
                return last["assessment_version"]
            ver = (last["assessment_version"] + 1) if last else 1
            report["assessment_version"] = ver
            c.execute("INSERT INTO onboarding.report (assessment_id, assessment_version, student_id, session_id, "
                      "report, created_at) VALUES (%s, %s, %s, %s, %s, %s)",
                      (aid, ver, report["student_id"], session_id, Jsonb(json.loads(json.dumps(report, default=str))),
                       now))
        return ver

    def latest_report(self, student_id: str) -> Optional[dict[str, Any]]:
        return self.conn().execute("SELECT * FROM onboarding.report WHERE student_id = %s "
                                   "ORDER BY created_at DESC, assessment_version DESC LIMIT 1", (student_id,)).fetchone()

    def pending_reports(self, limit: int = 20, max_attempts: int = 5) -> list[dict[str, Any]]:
        return self.conn().execute(
            "SELECT * FROM onboarding.report WHERE handed_off_at IS NULL AND attempts < %s "
            "ORDER BY created_at LIMIT %s", (max_attempts, limit)).fetchall()

    def mark_handoff(self, assessment_id: str, version: int, now: datetime, *, result: Optional[dict[str, Any]] = None,
                     error: Optional[str] = None) -> None:
        if error is None:
            self.conn().execute("UPDATE onboarding.report SET handed_off_at = %s, handoff = %s, attempts = attempts + 1, "
                                "last_error = NULL WHERE assessment_id = %s AND assessment_version = %s",
                                (now, Jsonb(json.loads(json.dumps(result or {}, default=str))), assessment_id, version))
        else:
            self.conn().execute("UPDATE onboarding.report SET attempts = attempts + 1, last_error = %s "
                                "WHERE assessment_id = %s AND assessment_version = %s",
                                (error[:2000], assessment_id, version))

    # ---------------------------------------------------------------- audit and events
    def audit(self, session_id: str, actor: str, command: str, outcome: str, now: datetime, *,
              rule: str = "", diff: Optional[dict[str, Any]] = None) -> int:
        r = self.conn().execute(
            "INSERT INTO onboarding.audit (session_id, actor, command, decision_rule, diff, outcome, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING audit_id",
            (session_id, actor, command, rule, Jsonb(diff or {}), outcome, now)).fetchone()
        return r["audit_id"]

    def deliver_events(self, sink: Any, now: datetime, *, limit: int = 50, max_attempts: int = 5,
                       student_id: Optional[str] = None) -> dict[str, int]:
        """Hand undelivered events to ``sink(row)`` in event order. Rows are claimed with FOR UPDATE SKIP LOCKED in
        one transaction, so concurrent consumers split the work instead of delivering twice. A row is marked
        delivered only when the sink returns; an exception counts an attempt and stores the error."""
        c = self.conn()
        out = {"delivered": 0, "failed": 0}
        with c.transaction():
            where, args = "", [max_attempts]
            if student_id:
                where, args = " AND student_id = %s", [max_attempts, student_id]
            rows = c.execute("SELECT * FROM onboarding.event WHERE delivered_at IS NULL AND attempts < %s" + where +
                             " ORDER BY event_id LIMIT %s FOR UPDATE SKIP LOCKED", (*args, limit)).fetchall()
            for r in rows:
                try:
                    sink(dict(r))
                except Exception as e:  # noqa: BLE001  kept for the next tick, with the reason
                    c.execute("UPDATE onboarding.event SET attempts = attempts + 1, last_error = %s "
                              "WHERE event_id = %s", (f"{type(e).__name__}: {e}"[:2000], r["event_id"]))
                    out["failed"] += 1
                    continue
                c.execute("UPDATE onboarding.event SET delivered_at = %s, attempts = attempts + 1, last_error = NULL "
                          "WHERE event_id = %s", (now, r["event_id"]))
                out["delivered"] += 1
        return out

    def event(self, topic: str, student_id: str, session_id: str, payload: dict[str, Any], key: str,
              now: datetime) -> Optional[int]:
        r = self.conn().execute(
            "INSERT INTO onboarding.event (topic, student_id, session_id, payload, idempotency_key, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (idempotency_key) DO NOTHING RETURNING event_id",
            (topic, student_id, session_id, Jsonb(payload), key, now)).fetchone()
        return r["event_id"] if r else None
