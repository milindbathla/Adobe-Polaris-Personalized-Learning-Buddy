"""Append-only, flush-on-write run recorder.

Every row goes through ``redact`` before it touches disk: the values of secret environment variables (API keys,
database passwords, the whole DATABASE_URL) are replaced by ``<redacted:NAME>`` wherever they appear, so a prompt,
an exception message or a connection error can never leak one into the logs.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import traceback
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Optional
from urllib.parse import urlsplit

SECRET_NAME = re.compile(r"(KEY|SECRET|PASSWORD|TOKEN|DATABASE_URL|^velona$)", re.I)


def _secret_values() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for k, v in os.environ.items():
        if not v or len(v) < 6 or not SECRET_NAME.search(k):
            continue
        out.append((k, v))
        if "://" in v:  # also the password part of a URL on its own
            try:
                pw = urlsplit(v).password
                if pw and len(pw) >= 4:
                    out.append((k + ":password", pw))
            except ValueError:
                pass
    return sorted(out, key=lambda kv: -len(kv[1]))


class Redactor:
    def __init__(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self.pairs = _secret_values()

    def __call__(self, text: str) -> str:
        for name, val in self.pairs:
            if val in text:
                text = text.replace(val, f"<redacted:{name}>")
        return text


def now_wall() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


class Recorder:
    AGENTS = ("profile_agent", "onboarding_agent", "goal_agent", "skill_gap_agent", "retrieval_agent",
              "recommendation_agent", "planning_agent", "calendar_agent", "learning_buddy_agent", "replanning_agent",
              "preflight", "harness")

    def __init__(self, root: Path, sim_id: str, sim_clock: Any = None):
        self.root = root
        self.sim_id = sim_id
        self.sim_clock = sim_clock
        self.redact = Redactor()
        self._lock = threading.RLock()
        self.step = 0
        self.phase = "init"
        self._parents: list[str] = []
        self.counters: dict[str, int] = {}
        for d in ("agent_logs", "state_snapshots/intermediate_states", "recommendations", "roadmaps", "calendar",
                  "conversation", "errors", "reports", "onboarding", "retrieval", "tests"):
            (root / d).mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ low level
    def _dump(self, obj: Any) -> str:
        return self.redact(json.dumps(obj, default=str, ensure_ascii=False))

    def jsonl(self, rel: str, row: dict[str, Any], fsync: bool = True) -> None:
        """Append one row and flush it; ``fsync`` also forces it to disk (off only for the very chatty SQL log)."""
        line = self._dump(row)
        with self._lock:
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
                fh.flush()
                if fsync:
                    os.fsync(fh.fileno())
            self.counters[rel] = self.counters.get(rel, 0) + 1

    def write_json(self, rel: str, data: Any) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        text = self.redact(json.dumps(data, default=str, ensure_ascii=False, indent=2))
        p.write_text(text, encoding="utf-8")
        return p

    def write_text(self, rel: str, text: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.redact(text), encoding="utf-8")
        return p

    def append_text(self, rel: str, text: str) -> None:
        with self._lock:
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(self.redact(text))
                fh.flush()

    def sim_now(self) -> Optional[str]:
        return self.sim_clock().isoformat() if self.sim_clock else None

    # ------------------------------------------------------------------ the trace
    def event(self, agent: str, component: str, operation: str, *, input: Any = None, output: Any = None,
              decision: Any = None, tool_call: Any = None, provider: Optional[str] = None, status: str = "ok",
              duration_ms: Optional[float] = None, error: Any = None, state_before: Any = None,
              state_after: Any = None, parent: Optional[str] = None) -> str:
        with self._lock:
            self.step += 1
            eid = f"ev_{self.step:05d}_{uuid.uuid4().hex[:6]}"
            row = {"event_id": eid, "simulation_id": self.sim_id, "step": self.step, "phase": self.phase,
                   "timestamp": now_wall(), "sim_time": self.sim_now(), "agent": agent, "component": component,
                   "operation": operation, "input": input, "output": output, "decision": decision,
                   "tool_call": tool_call, "provider": provider, "duration_ms": duration_ms, "status": status,
                   "parent_event_id": parent or (self._parents[-1] if self._parents else None), "error": error,
                   "state_before": state_before, "state_after": state_after}
            self.jsonl("execution_trace.jsonl", row)
            self.jsonl(f"agent_logs/{agent}.jsonl", row)
            return eid

    @contextmanager
    def span(self, agent: str, component: str, operation: str, *, input: Any = None, swallow: bool = False,
             error_meta: Optional[dict[str, Any]] = None) -> Iterator[dict[str, Any]]:
        """A timed step. The body may set ``out['output']``, ``out['decision']``, ``out['status']``. An exception is
        recorded as an error (and re-raised unless ``swallow``)."""
        out: dict[str, Any] = {"output": None, "decision": None, "status": "ok", "event_id": None}
        start_id = self.event(agent, component, operation + ":start", input=input, status="started")
        self._parents.append(start_id)
        t0 = time.perf_counter()
        try:
            yield out
        except Exception as e:  # noqa: BLE001
            ms = round((time.perf_counter() - t0) * 1000, 1)
            self._parents.pop()
            meta = dict(error_meta or {})
            err_id = self.error(component=component, message=f"{type(e).__name__}: {e}", exc=e,
                                operation=f"{agent}/{operation}", **meta)
            out["event_id"] = self.event(agent, component, operation, input=input, status="error", duration_ms=ms,
                                         error={"error_id": err_id, "type": type(e).__name__, "message": str(e)[:2000]},
                                         parent=start_id)
            out["status"] = "error"
            out["error_id"] = err_id
            if not swallow:
                raise
            return
        ms = round((time.perf_counter() - t0) * 1000, 1)
        self._parents.pop()
        out["event_id"] = self.event(agent, component, operation, input=input, output=out.get("output"),
                                     decision=out.get("decision"), status=out.get("status", "ok"), duration_ms=ms,
                                     parent=start_id)

    # ------------------------------------------------------------------ errors and checks
    def error(self, *, component: str, message: str, exc: Optional[BaseException] = None, operation: str = "",
              category: str = "runtime", severity: str = "medium", pre_existing: Optional[bool] = None,
              root_cause: str = "", fix_required: str = "", fixed: bool = False, fix_applied: str = "",
              files: Optional[list[str]] = None, validation: str = "", status: str = "Unresolved",
              trigger: Any = None, limitations: str = "") -> str:
        with self._lock:
            n = self.counters.get("errors", 0) + 1
            self.counters["errors"] = n
        err_id = f"ERR-{n:03d}"
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-6000:] if exc else None
        self.jsonl("errors/errors.jsonl", {
            "error_id": err_id, "timestamp": now_wall(), "sim_time": self.sim_now(), "simulation_step": self.step,
            "phase": self.phase, "component": component, "operation": operation, "category": category,
            "message": message[:4000], "exception_type": type(exc).__name__ if exc else None, "stack_trace": tb,
            "trigger": trigger, "root_cause": root_cause, "severity": severity, "pre_existing": pre_existing,
            "fix_required": fix_required, "fixed": fixed, "fix_applied": fix_applied, "files_modified": files or [],
            "validation": validation, "status": status, "remaining_limitations": limitations})
        return err_id

    def check(self, name: str, ok: bool, detail: Any = None, *, component: str = "harness",
              on_fail: Optional[dict[str, Any]] = None) -> bool:
        """A validation. A failed check with ``on_fail`` metadata is also entered in the error registry."""
        row = {"timestamp": now_wall(), "sim_time": self.sim_now(), "phase": self.phase, "check": name,
               "ok": bool(ok), "detail": detail}
        err_id = None
        if not ok and on_fail is not None:
            meta = dict(on_fail)
            msg = meta.pop("message", f"check failed: {name}")
            err_id = self.error(component=meta.pop("component", component), message=msg,
                                trigger={"check": name, "detail": detail}, **meta)
            row["error_id"] = err_id
        self.jsonl("checks.jsonl", row)
        self.event("harness", component, "check", input=name, output=detail, status="pass" if ok else "fail",
                   decision={"error_id": err_id} if err_id else None)
        return bool(ok)

    def snapshot(self, name: str, data: Any, final: bool = False) -> None:
        rel = f"state_snapshots/{name}.json" if final or name == "initial_state" else \
            f"state_snapshots/intermediate_states/{self.step:05d}_{name}.json"
        self.write_json(rel, {"simulation_id": self.sim_id, "taken_at": now_wall(), "sim_time": self.sim_now(),
                              "step": self.step, "name": name, "state": data})
