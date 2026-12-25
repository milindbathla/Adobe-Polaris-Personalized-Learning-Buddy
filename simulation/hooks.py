"""Observation hooks for a simulation run. None of them changes what the system decides.

- ``install_db_trace``: every SQL statement any component sends through psycopg (recommender store, onboarding,
  orchestrator memory, retrieval as kb_reader, calendar's KB reads) is logged to ``supabase_queries.jsonl``; writes
  also go to ``database_changes.jsonl``, and a write to the ``kb`` schema is flagged as a violation.
- ``TracingBackend``: wraps the orchestrator's real ``LiteLLMBackend``; every prompt, response, token count, latency
  and failure goes to ``llm_interactions.jsonl``.
- ``DisabledAssessment``: stands in for the assessment engine. Any use of it is refused (error code
  ``ASSESSMENT_DISABLED``) and written to ``assessment_audit.jsonl``.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Optional

from .recorder import Recorder, now_wall

_WRITE = re.compile(r"\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|ALTER|CREATE|DROP|GRANT|REVOKE)\b", re.I)
_TABLE = re.compile(r"\b(kb|student|onboarding|orchestrator|assessment|ingest|admin|public|auth|storage)\.([a-z_][a-z0-9_]*)",
                    re.I)
_local = threading.local()


def classify(sql: str) -> str:
    s = re.sub(r"^\s*(--[^\n]*\n\s*)*", "", sql).lstrip().upper()
    first = s.split(None, 1)[0] if s else ""
    if first in ("SET", "RESET", "BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE", "SHOW", "LISTEN", "NOTIFY"):
        return "session"
    if first in ("SELECT", "VALUES", "TABLE", "EXPLAIN"):
        return "read" if not re.search(r"\bpg_advisory", s, re.I) else "lock"
    if first == "WITH":
        return "write" if _WRITE.search(s) else "read"
    if first in ("INSERT", "UPDATE", "DELETE", "MERGE", "TRUNCATE", "ALTER", "CREATE", "DROP", "GRANT", "REVOKE",
                 "COPY"):
        return "write"
    return first.lower() or "unknown"


def install_db_trace(rec: Recorder) -> None:
    import psycopg

    if getattr(psycopg.Cursor, "_sim_traced", False):
        return
    orig_exec, orig_many = psycopg.Cursor.execute, psycopg.Cursor.executemany

    def _text(cur: Any, query: Any) -> str:
        if isinstance(query, bytes):
            return query.decode(errors="replace")
        if isinstance(query, str):
            return query
        try:
            return query.as_string(cur)
        except Exception:  # noqa: BLE001
            return repr(query)

    def _log(cur: Any, query: Any, params: Any, t0: float, err: Optional[BaseException], many: bool) -> None:
        if getattr(_local, "busy", False):
            return
        _local.busy = True
        try:
            sql = " ".join(_text(cur, query).split())
            kind = classify(sql)
            tables = sorted({f"{a.lower()}.{b.lower()}" for a, b in _TABLE.findall(sql)})
            try:
                host = cur.connection.info.host
                user = cur.connection.info.user
            except Exception:  # noqa: BLE001
                host = user = None
            try:
                rc = cur.rowcount
            except Exception:  # noqa: BLE001
                rc = None
            row = {"timestamp": now_wall(), "sim_time": rec.sim_now(), "phase": rec.phase, "step": rec.step,
                   "kind": kind, "tables": tables, "sql": sql[:1200], "params": repr(params)[:400] if params else None,
                   "many": many, "rowcount": rc, "ms": round((time.perf_counter() - t0) * 1000, 2),
                   "host": host, "db_user": user, "status": "error" if err else "ok",
                   "error": f"{type(err).__name__}: {str(err)[:500]}" if err else None}
            rec.jsonl("supabase_queries.jsonl", row, fsync=False)
            if kind == "write":
                rec.jsonl("database_changes.jsonl", row)
                if any(t.startswith("kb.") for t in tables) and not err:
                    rec.jsonl("errors/kb_write_violations.jsonl", row)
        finally:
            _local.busy = False

    def execute(self: Any, query: Any, params: Any = None, *args: Any, **kw: Any) -> Any:
        t0 = time.perf_counter()
        try:
            out = orig_exec(self, query, params, *args, **kw)
        except BaseException as e:
            _log(self, query, params, t0, e, False)
            raise
        _log(self, query, params, t0, None, False)
        return out

    def executemany(self: Any, query: Any, params_seq: Any, *args: Any, **kw: Any) -> Any:
        t0 = time.perf_counter()
        try:
            out = orig_many(self, query, params_seq, *args, **kw)
        except BaseException as e:
            _log(self, query, "<many>", t0, e, True)
            raise
        _log(self, query, "<many>", t0, None, True)
        return out

    psycopg.Cursor.execute = execute  # type: ignore[method-assign]
    psycopg.Cursor.executemany = executemany  # type: ignore[method-assign]
    psycopg.Cursor._sim_traced = True  # type: ignore[attr-defined]


class TracingBackend:
    """The orchestrator's Backend protocol around the real LiteLLMBackend (same model, key, schema mode)."""

    def __init__(self, inner: Any, rec: Recorder, provider: str):
        self.inner, self.rec, self.provider = inner, rec, provider
        self.name = getattr(inner, "name", "?")
        self.strict = getattr(inner, "strict", False)
        self.n = 0

    def complete(self, call: str, system: str, user: str, schema: Any, temperature: float):
        self.n += 1
        n = self.n
        t0 = time.perf_counter()
        row = {"call_no": n, "timestamp": now_wall(), "sim_time": self.rec.sim_now(), "phase": self.rec.phase,
               "step": self.rec.step, "call": call, "provider": self.provider, "model": self.name,
               "schema_mode": "STRICT" if self.strict else "JSON", "temperature": temperature,
               "system_prompt": system, "user_prompt": user,
               "schema_title": (schema or {}).get("title") if isinstance(schema, dict) else None}
        try:
            text, tin, tout = self.inner.complete(call, system, user, schema, temperature)
        except Exception as e:  # noqa: BLE001
            row.update(status="error", ms=round((time.perf_counter() - t0) * 1000, 1),
                       error=f"{type(e).__name__}: {str(e)[:1500]}")
            self.rec.jsonl("llm_interactions.jsonl", row)
            self.rec.error(component="LLM/LiteLLM", category="llm", severity="high",
                           message=f"LLM call {call} failed: {type(e).__name__}: {str(e)[:600]}", exc=e,
                           operation=f"llm:{call}", trigger={"call_no": n, "model": self.name})
            raise
        row.update(status="ok", ms=round((time.perf_counter() - t0) * 1000, 1), response=text,
                   prompt_tokens=tin, completion_tokens=tout)
        self.rec.jsonl("llm_interactions.jsonl", row)
        return text, tin, tout

    def embed(self, texts: list[str]) -> Any:
        out = self.inner.embed(texts)
        self.rec.jsonl("llm_interactions.jsonl", {"timestamp": now_wall(), "call": "embed", "n_texts": len(texts),
                                                  "status": "ok" if out else "unavailable", "model": self.name})
        return out


class AssessmentDisabled(RuntimeError):
    code = "ASSESSMENT_DISABLED"


class _Refuser:
    """An attribute path on the disabled engine (``assessment.store.list_sessions``): any deeper attribute is another
    refuser, and calling one records the attempt and refuses."""

    def __init__(self, path: str, rec: Recorder, attempts: list):
        object.__setattr__(self, "_path", path)
        object.__setattr__(self, "_rec", rec)
        object.__setattr__(self, "_attempts", attempts)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        return _Refuser(f"{object.__getattribute__(self, '_path')}.{name}", object.__getattribute__(self, "_rec"),
                        object.__getattribute__(self, "_attempts"))

    def __call__(self, *a: Any, **kw: Any) -> Any:
        path = object.__getattribute__(self, "_path")
        rec: Recorder = object.__getattribute__(self, "_rec")
        row = {"timestamp": now_wall(), "sim_time": rec.sim_now(), "phase": rec.phase, "step": rec.step,
               "attempted": path, "arg_keys": sorted(kw) + [f"arg{i}" for i in range(len(a))],
               "outcome": "REFUSED (assessment engine disabled for this simulation)"}
        object.__getattribute__(self, "_attempts").append(row)
        rec.jsonl("assessment_audit.jsonl", row)
        raise AssessmentDisabled(f"assessment engine disabled for this simulation (attempted {path})")

    def __iter__(self):  # iterating the disabled engine's data is a use of it too
        self()

    def __bool__(self) -> bool:
        return False


class DisabledAssessment:
    """Stands in for AssessmentService. Every attribute path is a _Refuser: reading it is harmless, calling it (or
    iterating it) records the attempt in assessment_audit.jsonl and raises AssessmentDisabled
    (gateway error code ASSESSMENT_DISABLED). Nothing of the real engine is imported."""

    def __init__(self, rec: Recorder):
        object.__setattr__(self, "_rec", rec)
        object.__setattr__(self, "attempts", [])

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        return _Refuser(name, object.__getattribute__(self, "_rec"), object.__getattribute__(self, "attempts"))
