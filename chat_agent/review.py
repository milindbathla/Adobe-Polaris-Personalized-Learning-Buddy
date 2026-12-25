"""The reply check (a second model reads the draft against this turn's tool results) and the follow-up chips.

Meaning judgements (does it answer, is it grounded, what next) go to a model, never to word rules. A reviewer that
fails or returns something unreadable counts as "ok": a check never blocks a reply.

A checked turn gets its chips from the check itself (one call); a turn that is not checked but used tools gets them
from ``follow_ups``, a short call. Both run on the reviewer model at minimal reasoning (2026-12-09 latency work: the
check took 13 s at the subagent model's default). The reviewer sees each tool result as long as the main model saw
it: cut at 1,500 characters it called facts the main model had read "not in the tool results" and sent good replies
back (21 of 49 reviewed turns, 6-9 Dec).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from . import catalog, prompts
from .llm import Backend

ARGS_CHARS = 300
FOLLOW_UPS = 3


@dataclass
class Review:
    ok: bool = True
    problem: str = ""
    follow_ups: list[str] = field(default_factory=list)


def _seen(trace: list[dict[str, Any]], result_chars: int) -> str:
    return "\n".join(f"{t['tool']} {json.dumps(t['args'], default=str)[:ARGS_CHARS]} -> "
                     f"{'ok' if t['ok'] else 'ERROR'} "
                     f"{json.dumps(catalog.slim_traces(t['result']), default=str, separators=(',', ':'))[:result_chars]}"
                     for t in trace) or "(no tools were called)"


def _json(text: str) -> dict[str, Any]:
    return json.loads(re.search(r"\{.*\}", text, re.S).group(0))  # the JSON wrapper, not a meaning judgement


def review(backend: Backend, state_card: str, question: str, trace: list[dict[str, Any]], draft: str,
           result_chars: int = 12000) -> Review:
    user = "\n\n".join([prompts.data_block("STATE CARD", state_card), prompts.data_block("STUDENT MESSAGE", question),
                        prompts.data_block("TOOL CALLS THIS TURN", _seen(trace, result_chars)),
                        prompts.data_block("DRAFT REPLY", draft)])
    try:
        d = _json(backend.complete([{"role": "system", "content": prompts.REVIEW_SYSTEM},
                                    {"role": "user", "content": user}], []).text)
    except Exception:  # noqa: BLE001
        return Review()
    fix = d.get("verdict") == "fix" and str(d.get("problem") or "").strip()
    ups = [str(u).strip()[:100] for u in d.get("follow_ups") or [] if str(u).strip()][:FOLLOW_UPS]
    return Review(ok=not fix, problem=str(d.get("problem") or "").strip()[:500], follow_ups=ups)


def follow_ups(backend: Backend, question: str, trace: list[dict[str, Any]], reply: str) -> list[str]:
    """Up to three next questions in the student's words. Tool names only, not results: the chips are about where
    the chat can go, and a short prompt keeps this call to about a second."""
    tools = ", ".join(dict.fromkeys(t["tool"] for t in trace if t["tool"] != "load_skill")) or "none"
    user = "\n\n".join([prompts.data_block("STUDENT MESSAGE", question), prompts.data_block("TOOLS USED", tools),
                        prompts.data_block("REPLY", reply)])
    try:
        d = _json(backend.complete([{"role": "system", "content": prompts.FOLLOW_UP_SYSTEM},
                                    {"role": "user", "content": user}], []).text)
    except Exception:  # noqa: BLE001  no chips is fine
        return []
    return [str(u).strip()[:100] for u in d.get("follow_ups") or [] if str(u).strip()][:FOLLOW_UPS]
