"""A readable trace of every chat turn (D141).

What is recorded, all tied to the turn by ``turn_id``:
- every model call made in this process through LiteLLM, whoever makes it (the agent, the reviewer, the guard
  model, the summariser): model, purpose, prompt messages, tool names offered, reply, tokens, latency, error;
- the guard's, the reply check's, the grounding check's and mem0's outcomes (``event``);
- every tool call, with arguments, result, duration and error, in ``chat.message`` (agent._one_call).

Each record is also one log line, so ``docker compose logs chat_agent`` shows a turn as it happens. One turn,
whole:  python -m chat_agent.trace <turn_id> [--full]   or   python -m chat_agent.trace --last S1024

Keys are never recorded: only the messages and the reply are read from a call, not its arguments.
"""
from __future__ import annotations

import argparse
import contextvars
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any, Iterator, Optional

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

log = logging.getLogger("chat_agent.trace")
_cur: contextvars.ContextVar[Optional[dict[str, Any]]] = contextvars.ContextVar("chat_trace", default=None)
_url = ""
CLIP = 20000  # characters kept per message in a model-call record


class Pool(ThreadPoolExecutor):
    """A thread pool whose tasks run in the submitter's context, so a model call made in a worker still knows
    which turn it belongs to."""

    def submit(self, fn, /, *a, **kw):  # noqa: ANN001, ANN201
        return super().submit(contextvars.copy_context().run, fn, *a, **kw)


def configure(conninfo: str) -> None:
    global _url
    _url = conninfo


def bind(sid: str, session_id: str, turn_id: str, agent_id: Optional[str] = None, purpose: str = "main") -> None:
    _cur.set({"sid": sid, "session": session_id, "turn": turn_id, "agent": agent_id, "purpose": purpose})


@contextmanager
def purpose(name: str) -> Iterator[None]:
    """Names what the model calls inside the block are for (review, guard, summary ...)."""
    c = _cur.get()
    tok = _cur.set({**c, "purpose": name}) if c else None
    try:
        yield
    finally:
        if tok is not None:
            _cur.reset(tok)


def event(kind: str, name: str, data: Optional[dict[str, Any]] = None, ok: bool = True, ms: Optional[int] = None,
          model_purpose: Optional[str] = None) -> None:
    c = _cur.get()
    # the table keeps the whole record; the log line is a readable summary (a model call's prompt is thousands of characters)
    log.info("%s %s ok=%s ms=%s purpose=%s turn=%s %s", kind, name, ok, ms, model_purpose or (c and c["purpose"]), c and c["turn"],
             _summary(kind, data))
    if not (c and _url):
        return
    try:
        with psycopg.connect(_url, autocommit=True) as conn:
            conn.execute("INSERT INTO chat.trace (turn_id, session_id, student_id, agent_id, kind, name, purpose, ms, "
                         "ok, data) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                         (c["turn"], c["session"], c["sid"], c["agent"], kind, name,
                          model_purpose or c["purpose"], ms, ok, Jsonb(data or {}, dumps=lambda o: json.dumps(o, default=str))))
    except Exception as e:  # noqa: BLE001  a trace failure never fails a turn
        log.warning("trace write failed: %s", e)


def tool_line(name: str, args: Any, ok: bool, ms: int, result: Any, agent_id: Optional[str]) -> None:
    log.info("tool %s ok=%s ms=%d agent=%s args=%s result=%s", name, ok, ms, agent_id or "main", _short(args),
             _short(result))


def _summary(kind: str, data: Optional[dict[str, Any]]) -> str:
    d = data or {}
    if kind == "model":
        tok = d.get("tokens") or {}
        calls = ", ".join(f"{c['name']}({_short(c['arguments'], 120)})" for c in d.get("tool_calls") or [])
        return (f"tokens={tok.get('prompt')}->{tok.get('completion')} tools_offered={len(d.get('tools_offered') or [])}"
                + (f" ERROR={d['error']}" if d.get("error") else "")
                + (f" asks_for=[{calls}]" if calls else "") + f" reply={_short(d.get('reply'), 160)}")
    return _short(d)


def _short(v: Any, n: int = 300) -> str:
    s = json.dumps(v, default=str, ensure_ascii=False) if v is not None else ""
    return s if len(s) <= n else s[:n] + "..."


# ---------------------------------------------------------------------- model calls
def install_litellm() -> None:
    """Wrap litellm.completion once for the whole process: the chat agent's backends and the orchestrator's guard
    model both call it."""
    import litellm

    if getattr(litellm.completion, "_traced", False):
        return
    orig = litellm.completion

    def completion(*a: Any, **kw: Any) -> Any:
        t0 = time.perf_counter()
        try:
            resp = orig(*a, **kw)
        except Exception as e:
            _model_call(kw, None, t0, e)
            raise
        _model_call(kw, resp, t0, None)
        return resp

    completion._traced = True  # type: ignore[attr-defined]
    litellm.completion = completion


def _model_call(kw: dict[str, Any], resp: Any, t0: float, err: Optional[Exception]) -> None:
    ms = int((time.perf_counter() - t0) * 1000)
    data: dict[str, Any] = {
        "messages": [{**m, "content": _clip(m.get("content"))} if isinstance(m, dict) else str(m)
                     for m in kw.get("messages") or []],
        "tools_offered": [t.get("function", {}).get("name") for t in kw.get("tools") or []]}
    if err is not None:
        data["error"] = f"{type(err).__name__}: {err}"
    else:
        try:
            msg = resp.choices[0].message
            data["reply"] = _clip(msg.content)
            data["tool_calls"] = [{"name": tc.function.name, "arguments": tc.function.arguments}
                                  for tc in getattr(msg, "tool_calls", None) or []]
            u = getattr(resp, "usage", None)
            det = getattr(u, "prompt_tokens_details", None)  # tokens the provider read from its prompt cache
            cached = getattr(det, "cached_tokens", None) or getattr(u, "cache_read_input_tokens", None)
            data["tokens"] = {"prompt": getattr(u, "prompt_tokens", None), "completion": getattr(u, "completion_tokens", None),
                              "cached": cached}
        except Exception as e:  # noqa: BLE001
            data["unreadable_response"] = str(e)
    event("model", str(kw.get("model")), data, ok=err is None, ms=ms)


def _clip(v: Any) -> Any:
    return v if not isinstance(v, str) or len(v) <= CLIP else v[:CLIP] + f"... [cut {len(v) - CLIP}]"


# ---------------------------------------------------------------------- read one turn
def read_turn(conninfo: str, turn_id: str) -> list[dict[str, Any]]:
    """Everything of one turn in time order: the student's and the reply's messages, tool calls, trace rows."""
    with psycopg.connect(conninfo, row_factory=dict_row) as c:
        rows = c.execute(
            "SELECT at, 'message' AS kind, role AS name, agent_id, text, tool_name, tool_args, tool_ok, tool_result, "
            "duration_ms AS ms, NULL::jsonb AS data, NULL::text AS purpose, seq FROM chat.message WHERE turn_id = %s "
            "UNION ALL SELECT at, kind, name, agent_id, '', NULL, NULL, ok, NULL, ms, data, purpose, 0 "
            "FROM chat.trace WHERE turn_id = %s ORDER BY at, seq", (turn_id, turn_id)).fetchall()
    return rows


def render(rows: list[dict[str, Any]], full: bool = False) -> str:
    out = []
    for r in rows:
        who = f"[{r['agent_id']}] " if r["agent_id"] else ""
        t = r["at"].strftime("%H:%M:%S.%f")[:-3]
        ms = f" {r['ms']}ms" if r["ms"] is not None else ""
        if r["kind"] == "message" and r["tool_name"]:
            line = f"tool {r['tool_name']}{ms} {'ok' if r['tool_ok'] else 'FAILED'}\n    args:   {_short(r['tool_args'], 2000 if full else 200)}" \
                   f"\n    result: {_short(r['tool_result'], 4000 if full else 300)}"
        elif r["kind"] == "message":
            line = f"{r['name']}: {r['text'] if full else r['text'][:300]}"
        elif r["kind"] == "model":
            d = r["data"]
            tok = d.get("tokens") or {}
            head = f"model {r['name']} ({r['purpose']}){ms} {tok.get('prompt')}->{tok.get('completion')} tokens" \
                   + (f" ({tok['cached']} cached)" if tok.get("cached") else "")
            if d.get("error"):
                head += f" ERROR {d['error']}"
            calls = ", ".join(f"{c['name']}({_short(c['arguments'], 80)})" for c in d.get("tool_calls") or [])
            line = f"{head}\n    reply: {_short(d.get('reply'), 2000 if full else 200)}" + (f"\n    asked for: {calls}" if calls else "")
            if full:
                line += "\n    prompt:\n" + "\n".join(f"      <{m.get('role')}> {m.get('content')}" for m in d["messages"] if isinstance(m, dict))
        else:
            line = f"{r['kind']} {r['name']}{ms}{'' if r['tool_ok'] is not False else ' FAILED'} {_short(r['data'], 2000 if full else 300)}"
        out.append(f"{t} {who}{line}")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(prog="chat_agent.trace", description="Print one chat turn's full trace.")
    ap.add_argument("turn_id", nargs="?")
    ap.add_argument("--last", metavar="STUDENT", help="the student's most recent turn")
    ap.add_argument("--full", action="store_true", help="whole prompts and results")
    a = ap.parse_args()
    try:
        import envfile
        envfile.load()
    except Exception:  # noqa: BLE001
        pass
    url = os.getenv("CHAT_DATABASE_URL") or os.getenv("DATABASE_URL") or ""
    tid = a.turn_id
    if a.last:
        with psycopg.connect(url) as c:
            row = c.execute("SELECT turn_id FROM chat.message WHERE student_id = %s AND turn_id IS NOT NULL "
                            "ORDER BY at DESC, seq DESC LIMIT 1", (a.last,)).fetchone()
        tid = row[0] if row else None
    if not tid:
        ap.error("give a turn id or --last STUDENT")
    print(render(read_turn(url, tid), a.full))


if __name__ == "__main__":
    main()
