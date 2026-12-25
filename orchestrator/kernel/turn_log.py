"""Per-turn debug log: one markdown section per chat turn, for finding where a reply went wrong (D114).

Off by default. Set ``ORCH_TURN_LOG`` to a file path (for example ``logs/log.md``) to switch it on. Each turn then
appends, in the order they happened:

- the student's message and the guard's risk scores (an off-topic score >= 0.8 refuses the turn);
- which path answered (a shortcut, the V2 agent, or the legacy classifier) and why;
- every model call: the call name, the route that answered, the full system and user prompt, the raw reply text,
  the model's reasoning text when the provider returns one, tokens, latency, and why a call was skipped or failed;
- every retrieval step: the subject words searched, how each resolved, the tools run and what they returned;
- database errors that retrieval otherwise swallows (a missing view or grant), so a silent empty answer shows up;
- the kernel's outcomes and the final reply text.

Why a file and not the audit table: the audit keeps a decision record (call names, token counts) and deliberately no
prompt text; this log is a local developer aid that holds the prompts in full. It is never read by the app, it is
git-ignored (``logs/``), and anything that looks like an API key is masked before it is written.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional

ENV = "ORCH_TURN_LOG"
_local = threading.local()
_write_lock = threading.Lock()
_active: dict[str, "_Turn"] = {}  # student id -> open turn, so calls made on a worker thread still land in it
_active_lock = threading.Lock()
_KEYISH = re.compile(r"(AIza[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z_\-]{16,}|Bearer\s+[0-9A-Za-z._\-]{16,})")


def path() -> Optional[Path]:
    p = (os.getenv(ENV) or "").strip()
    if not p:
        return None
    pp = Path(p)
    return pp if pp.is_absolute() else Path(__file__).resolve().parents[2] / pp


def enabled() -> bool:
    return path() is not None


def _max_chars() -> int:
    try:
        return int(os.getenv("ORCH_TURN_LOG_MAX_CHARS", "20000"))
    except ValueError:
        return 20000


def _text(v: Any) -> str:
    if isinstance(v, str):
        s = v
    else:
        try:
            s = json.dumps(v, ensure_ascii=False, indent=2, default=str)
        except (TypeError, ValueError):
            s = repr(v)
    s = _KEYISH.sub("***", s).replace("````", "` ` ` `")
    cap = _max_chars()
    return s if len(s) <= cap else s[:cap] + f"\n... [{len(s) - cap} more characters cut; raise ORCH_TURN_LOG_MAX_CHARS]"


class _Turn:
    def __init__(self, sid: str, ses: str, tid: str, text: str):
        self.sid, self.ses, self.tid, self.text = sid, ses, tid, text
        self.t0 = time.perf_counter()
        self.started = time.strftime("%Y-%m-%d %H:%M:%S")
        self.lines: list[str] = []
        self.n = 0
        self.lock = threading.Lock()

    def add(self, title: str, body: Any = None, *, fence: str = "", thread_note: str = "") -> None:
        ms = round((time.perf_counter() - self.t0) * 1000)
        with self.lock:
            self.n += 1
            self.lines.append(f"\n### {self.n}. {title}  _(+{ms} ms{thread_note})_\n")
            if body is None or body == "":
                return
            if isinstance(body, str) and not fence:
                self.lines.append(_text(body) + "\n")
            else:
                self.lines.append(f"````{fence or 'json'}\n{_text(body)}\n````\n")


def _current() -> tuple[Optional[_Turn], str]:
    t = getattr(_local, "turn", None)
    if t is not None:
        return t, ""
    with _active_lock:  # a worker thread (vector prefetch, async agent): attach to the one open turn, if unambiguous
        if len(_active) == 1:
            return next(iter(_active.values())), ", other thread"
    return None, ""


def begin(sid: str, ses: str, tid: str, text: str) -> None:
    if not enabled():
        return
    t = _Turn(sid, ses, tid, text)
    _local.turn = t
    with _active_lock:
        _active[sid] = t


def event(title: str, body: Any = None, *, fence: str = "") -> None:
    """Add one step to the open turn. A no-op when the log is off or no turn is open."""
    if not enabled():
        return
    t, note = _current()
    if t is not None:
        t.add(title, body, fence=fence, thread_note=note)


def section(title: str, parts: list[tuple[str, Any]]) -> None:
    """One step with several labelled blocks (a model call: system prompt, user prompt, reply)."""
    if not enabled():
        return
    t, note = _current()
    if t is None:
        return
    t.add(title, None, thread_note=note)
    with t.lock:
        for label, body in parts:
            if body is None or body == "":
                continue
            fence = "json" if not isinstance(body, str) else "text"
            t.lines.append(f"<details><summary>{label}</summary>\n\n````{fence}\n{_text(body)}\n````\n</details>\n")


def end(reply_text: str, extra: Optional[dict[str, Any]] = None) -> None:
    t = getattr(_local, "turn", None)
    _local.turn = None
    if t is None:
        return
    with _active_lock:
        if _active.get(t.sid) is t:
            _active.pop(t.sid, None)
    p = path()
    if p is None:
        return
    total = round((time.perf_counter() - t.t0) * 1000)
    head = (f"\n---\n\n## Turn {t.tid} · {t.started} · {total} ms\n\n"
            f"- student `{t.sid}`, session `{t.ses}`\n\n**Query:** {_text(t.text)}\n")
    tail = f"\n### Final reply\n\n{_text(reply_text) or '_(empty)_'}\n"
    if extra:
        tail += f"\n````json\n{_text(extra)}\n````\n"
    with _write_lock:
        p.parent.mkdir(parents=True, exist_ok=True)
        new = not p.exists()
        with p.open("a", encoding="utf-8") as f:
            if new:
                f.write("# Turn log\n\nOne section per chat turn (ORCH_TURN_LOG). Newest at the bottom. "
                        "Expand a model call to see its prompts and raw reply.\n")
            f.write(head + "".join(t.lines) + tail)
