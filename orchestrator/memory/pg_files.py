"""The orchestrator's per-student memory on Postgres (migration 0016; CLAUDE.md step S0.5; decisions D34, D37).

``PgStudentFiles`` has the interface of ``StudentFiles`` (load / save / delete one named document per student,
a per-student lock, a cache signature, append-only lines), so the persona, semantic, episode, turn, state and
audit stores run unchanged on top of it. Each document is stored as one row per record:

    persona.json             -> orchestrator.persona_entry   (entries, by entry_id)
    semantic.json            -> orchestrator.semantic_fact   (facts, by fact_id)
    episodes.json            -> orchestrator.episode         (episodes, by episode_id)
    turns.json               -> orchestrator.turn            (turns, by turn_id)
    orchestrator_state.json  -> orchestrator.state           (one row)
    audit.jsonl              -> orchestrator.audit           (append-only rows)
    events.jsonl             -> not persisted (D37)

A save writes only the rows that changed and removes records the new document no longer holds, in one
transaction. The per-student lock is an in-process re-entrant lock plus a Postgres advisory lock, so the gateway
and the orchestrator processes cannot interleave one student's writes (CLAUDE.md section 3). Every read and write is
scoped by student id, as in the JSON store (main 5.4.4).
"""
from __future__ import annotations

import json
import re
import threading
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


@dataclass(frozen=True)
class _ListDoc:
    table: str
    list_key: str
    id_key: str
    columns: tuple[str, ...]          # filter columns copied from the record (besides doc)


LISTS: dict[str, _ListDoc] = {
    "persona.json": _ListDoc("orchestrator.persona_entry", "entries", "entry_id", ("kind", "status", "text")),
    "semantic.json": _ListDoc("orchestrator.semantic_fact", "facts", "fact_id", ("kind", "status", "text")),
    "episodes.json": _ListDoc("orchestrator.episode", "episodes", "episode_id", ("session_id",)),
    "turns.json": _ListDoc("orchestrator.turn", "turns", "turn_id", ("role", "session_id", "at", "text")),
}
STATE = "orchestrator_state.json"
AUDIT = "audit.jsonl"
NOT_PERSISTED = {"events.jsonl"}  # the change-event log (D37)


class UnknownStudentError(LookupError):
    """Memory can only be kept for a student of the shared record (student.student, D34)."""


def _canon(v: Any) -> str:
    return json.dumps(v, sort_keys=True, ensure_ascii=False, default=str)


def _col(rec: dict[str, Any], name: str) -> Any:
    v = rec.get(name)
    if name in ("text", "role", "session_id", "kind", "status"):
        return "" if v is None else str(v)
    return v


class PgStudentFiles:
    def __init__(self, conninfo: "str | Callable[[], str]"):
        self._conninfo = conninfo
        self._local = threading.local()
        self._all: list[psycopg.Connection] = []
        self._locks: dict[str, threading.RLock] = defaultdict(threading.RLock)
        self._g = threading.Lock()
        self._writes: dict[tuple[str, str], int] = defaultdict(int)  # local write counter, part of the signature

    # ------------------------------------------------------------------ connection
    def conn(self) -> psycopg.Connection:
        from recommendation_system.src.db_retry import connect_with_retry, track, usable
        c = getattr(self._local, "conn", None)
        if not usable(c):  # closed, or broken by a dropped connection (RC8): open a fresh one
            url = self._conninfo() if callable(self._conninfo) else self._conninfo
            c = connect_with_retry(lambda: psycopg.connect(url, row_factory=dict_row, autocommit=True))
            self._local.conn = track(c)
            with self._g:
                self._all.append(c)
        return c

    def close(self) -> None:
        with self._g:
            for c in self._all:
                try:
                    c.close()
                except Exception:  # noqa: BLE001
                    pass
            self._all.clear()

    # ------------------------------------------------------------------ the StudentFiles interface
    @staticmethod
    def _check(sid: str) -> str:
        if not _ID.match(sid or ""):
            raise ValueError(f"bad student id {sid!r}")
        return sid

    @contextmanager
    def lock(self, sid: str) -> Iterator[None]:
        self._check(sid)
        with self._g:
            rl = self._locks[sid]
        with rl:
            depth = getattr(self._local, "depth", None)
            if depth is None:
                depth = self._local.depth = defaultdict(int)
            outer = depth[sid] == 0
            if outer:
                self.conn().execute("SELECT pg_advisory_lock(hashtext(%s))", (f"orchestrator:{sid}",))
            depth[sid] += 1
            try:
                yield
            finally:
                depth[sid] -= 1
                if outer:
                    self.conn().execute("SELECT pg_advisory_unlock(hashtext(%s))", (f"orchestrator:{sid}",))

    def students(self) -> list[str]:
        return [r["student_id"] for r in self.conn().execute(
            "SELECT student_id FROM orchestrator.state UNION SELECT student_id FROM orchestrator.turn "
            "UNION SELECT student_id FROM orchestrator.persona_entry ORDER BY 1")]

    def load(self, sid: str, name: str, default: Any) -> Any:
        self._check(sid)
        if name in LISTS:
            spec = LISTS[name]
            rows = self.conn().execute(f"SELECT doc FROM {spec.table} WHERE student_id = %s ORDER BY ord",
                                       (sid,)).fetchall()
            if not rows:
                return json.loads(json.dumps(default))
            return {"student_id": sid, spec.list_key: [r["doc"] for r in rows]}
        if name == STATE:
            r = self.conn().execute("SELECT doc FROM orchestrator.state WHERE student_id = %s", (sid,)).fetchone()
            return json.loads(json.dumps(default)) if r is None else r["doc"]
        if name in NOT_PERSISTED:
            return json.loads(json.dumps(default))
        raise KeyError(f"no Postgres mapping for orchestrator document {name!r}")

    def save(self, sid: str, name: str, data: Any) -> None:
        self._check(sid)
        try:
            if name in LISTS:
                self._save_list(sid, LISTS[name], list((data or {}).get(LISTS[name].list_key) or []))
            elif name == STATE:
                self.conn().execute(
                    "INSERT INTO orchestrator.state (student_id, doc) VALUES (%s, %s) ON CONFLICT (student_id) DO "
                    "UPDATE SET doc = EXCLUDED.doc, updated_at = clock_timestamp() "
                    "WHERE orchestrator.state.doc IS DISTINCT FROM EXCLUDED.doc", (sid, Jsonb(data)))
            elif name in NOT_PERSISTED:
                return
            else:
                raise KeyError(f"no Postgres mapping for orchestrator document {name!r}")
        except psycopg.errors.ForeignKeyViolation as e:
            raise UnknownStudentError(f"student {sid!r} is not in the shared record (student.student)") from e
        self._writes[(sid, name)] += 1

    def _save_list(self, sid: str, spec: _ListDoc, items: list[dict[str, Any]]) -> None:
        c = self.conn()
        cols = spec.columns
        with c.transaction():
            have = {r["k"]: (r["ord"], _canon(r["doc"])) for r in c.execute(
                f"SELECT {spec.id_key} AS k, ord, doc FROM {spec.table} WHERE student_id = %s", (sid,))}
            seen: set[str] = set()
            for i, rec in enumerate(items):
                k = str(rec[spec.id_key])
                if k in seen:
                    continue  # a duplicate id in one document: the first copy wins, as a JSON reader would see it
                seen.add(k)
                old = have.get(k)
                if old is not None and old == (i, _canon(rec)):
                    continue
                vals = [_col(rec, x) for x in cols]
                if old is None:
                    c.execute(f"INSERT INTO {spec.table} (student_id, {spec.id_key}, ord, {', '.join(cols)}, doc) "
                              f"VALUES (%s, %s, %s, {', '.join(['%s'] * len(cols))}, %s)",
                              [sid, k, i, *vals, Jsonb(rec)])
                else:
                    sets = ", ".join(f"{x} = %s" for x in cols)
                    c.execute(f"UPDATE {spec.table} SET ord = %s, {sets}, doc = %s, updated_at = clock_timestamp() "
                              f"WHERE student_id = %s AND {spec.id_key} = %s", [i, *vals, Jsonb(rec), sid, k])
            gone = [k for k in have if k not in seen]
            if gone:  # a record the document no longer holds (episode deleted, memory wiped)
                c.execute(f"DELETE FROM {spec.table} WHERE student_id = %s AND {spec.id_key} = ANY(%s)", (sid, gone))

    # ------------------------------------------------ memory vectors (orchestrator.memory_embedding, D84)
    def put_vector(self, sid: str, kind: str, owner_id: str, text_hash: str, model: str, vec: list[float]) -> None:
        self._check(sid)
        self.conn().execute(
            "INSERT INTO orchestrator.memory_embedding (student_id, owner_kind, owner_id, model, text_hash, dims, "
            "vector) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (owner_kind, owner_id, model) DO UPDATE SET "
            "student_id = EXCLUDED.student_id, text_hash = EXCLUDED.text_hash, dims = EXCLUDED.dims, "
            "vector = EXCLUDED.vector, embedded_at = now()",
            (sid, kind, owner_id, model, text_hash, len(vec), [float(x) for x in vec]))

    def drop_vectors(self, sid: str, kind: str, owner_ids: Optional[list[str]] = None) -> None:
        """Forget, delete and wipe remove the vector with the text (an erased fact must not be findable)."""
        self._check(sid)
        if owner_ids is None:
            self.conn().execute("DELETE FROM orchestrator.memory_embedding WHERE student_id = %s AND owner_kind = %s",
                                (sid, kind))
        elif owner_ids:
            self.conn().execute("DELETE FROM orchestrator.memory_embedding WHERE student_id = %s AND owner_kind = %s "
                                "AND owner_id = ANY(%s)", (sid, kind, owner_ids))

    def get_vectors(self, sid: str, kind: str, model: str) -> dict[str, tuple[str, list[float]]]:
        """owner_id -> (text_hash, vector). Callers ignore a vector whose hash no longer matches the text."""
        self._check(sid)
        return {r["owner_id"]: (r["text_hash"], r["vector"]) for r in self.conn().execute(
            "SELECT owner_id, text_hash, vector FROM orchestrator.memory_embedding WHERE student_id = %s "
            "AND owner_kind = %s AND model = %s", (sid, kind, model))}

    def delete(self, sid: str, name: str) -> None:
        self._check(sid)
        if name in LISTS:
            self.conn().execute(f"DELETE FROM {LISTS[name].table} WHERE student_id = %s", (sid,))
        elif name == STATE:
            self.conn().execute("DELETE FROM orchestrator.state WHERE student_id = %s", (sid,))
        elif name == AUDIT:
            raise PermissionError("the audit log is append-only")
        elif name not in NOT_PERSISTED:
            raise KeyError(f"no Postgres mapping for orchestrator document {name!r}")
        self._writes[(sid, name)] += 1

    def sig(self, sid: str, name: str) -> Optional[tuple[Any, ...]]:
        """Cache signature: changes whenever this process or another one writes the document."""
        if name not in LISTS:
            return None
        r = self.conn().execute(f"SELECT count(*) AS n, max(updated_at) AS t FROM {LISTS[name].table} "
                                f"WHERE student_id = %s", (self._check(sid),)).fetchone()
        return (r["n"], r["t"], self._writes[(sid, name)]) if r["n"] else None

    # ------------------------------------------------------------------ append-only lines (the audit log)
    def append_line(self, sid: str, name: str, line: str) -> None:
        self._check(sid)
        if name in NOT_PERSISTED:
            return
        if name != AUDIT:
            raise KeyError(f"{name!r} is not an append-only document")
        rec = json.loads(line)
        try:
            self.conn().execute(
                "INSERT INTO orchestrator.audit (audit_id, student_id, at, actor, command, outcome, doc) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (audit_id) DO NOTHING",
                (rec["audit_id"], sid, str(rec.get("at") or ""), str(rec.get("actor") or ""), rec.get("command"),
                 str(rec.get("outcome") or ""), Jsonb(rec)))
        except psycopg.errors.ForeignKeyViolation as e:
            raise UnknownStudentError(f"student {sid!r} is not in the shared record (student.student)") from e

    def read_lines(self, sid: str, name: str) -> list[str]:
        self._check(sid)
        if name in NOT_PERSISTED:
            return []
        if name != AUDIT:
            raise KeyError(f"{name!r} is not an append-only document")
        return [json.dumps(r["doc"], ensure_ascii=False) for r in self.conn().execute(
            "SELECT doc FROM orchestrator.audit WHERE student_id = %s ORDER BY seq", (sid,))]
