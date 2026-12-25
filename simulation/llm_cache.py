"""Record / replay cache for every LiteLLM call in a simulation run, so an interrupted run resumes without spending
provider credit again.

Every successful completion / embedding is appended (and fsynced) to ``<run>/llm_cache.jsonl``. On ``--resume`` the
journey restarts from the beginning; each call whose normalised request matches a recorded one is answered from the
file, so the simulated world is rebuilt call by call, and the first call that has no recorded answer (the point where
the old run stopped) goes to the provider and is appended. The stack runs on the injected SimClock and seeded RNGs,
so the replayed calls arrive in the same order.

Matching: hash of (entry, model, normalised messages or input). Normalisation masks what differs between two
executions of the same journey: the new synthetic student id (onboarding assigns the next free one), uuid / hex
suffixes of ids (memory entries, events, cards, sessions) and wall-clock timings. A miss is never forced onto a
recorded answer: it is a live call, logged as a divergence while recorded answers remain unused.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Optional

_MASKS = [
    (re.compile(r"\bS\d{4,5}\b"), "S####"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"), "<uuid>"),
    (re.compile(r"(?<=[_:-])[0-9a-f]{6,32}\b"), "<hex>"),
    (re.compile(r"\b[0-9a-f]{10,32}\b"), "<hex>"),
    (re.compile(r"\b\d+(\.\d+)?\s?ms\b"), "<ms>"),
    (re.compile(r'"ms":\s*[0-9.]+'), '"ms":0'),
]


def normalise(text: str) -> str:
    for rx, rep in _MASKS:
        text = rx.sub(rep, text)
    return text


def request_key(entry: str, model: str, kw: dict[str, Any], args: tuple) -> str:
    if "embedding" in entry:
        body: Any = kw.get("input") if "input" in kw else (args[1] if len(args) > 1 else None)
    else:
        body = kw.get("messages") if "messages" in kw else (args[1] if len(args) > 1 else None)
    extra = {k: kw.get(k) for k in ("response_format", "temperature", "max_tokens", "dimensions") if k in kw}
    raw = json.dumps({"entry": "embedding" if "embedding" in entry else "completion", "model": model,
                      "body": body, "extra": extra}, sort_keys=True, default=str)
    return hashlib.sha256(normalise(raw).encode()).hexdigest()


class ReplayCache:
    def __init__(self, path: Path, replay: bool):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.pending: dict[str, deque] = defaultdict(deque)
        self.loaded = 0
        if replay and self.path.exists():
            with self.path.open(encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:  # a torn last line from a crash: ignored
                        continue
                    self.pending[row["key"]].append(row)
                    self.loaded += 1
        self.path.touch()  # a run with no calls yet can still be resumed
        self.hits = 0
        self.live = 0
        self.divergences: list[dict[str, Any]] = []

    @property
    def unused(self) -> int:
        return sum(len(q) for q in self.pending.values())

    def get(self, key: str, entry: str) -> Optional[Any]:
        with self.lock:
            q = self.pending.get(key)
            if not q:
                return None
            row = q.popleft()
            self.hits += 1
        import litellm
        if "embedding" in entry:
            return litellm.EmbeddingResponse(**row["response"])
        return litellm.ModelResponse(**row["response"])

    def miss(self, key: str, info: dict[str, Any]) -> None:
        with self.lock:
            self.live += 1
            if self.unused:
                self.divergences.append({**info, "key": key, "unused_recorded": self.unused})

    def put(self, key: str, entry: str, model: str, resp: Any, sim_time: Optional[str]) -> None:
        try:
            data = json.loads(resp.model_dump_json())
        except Exception:  # noqa: BLE001  an unexpected response type: not cached
            return
        row = {"key": key, "entry": entry, "model": model, "sim_time": sim_time, "response": data}
        line = json.dumps(row, default=str) + "\n"
        with self.lock:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())

    def stats(self) -> dict[str, Any]:
        return {"recorded_loaded": self.loaded, "replayed": self.hits, "live_calls": self.live,
                "recorded_unused": self.unused, "divergences": len(self.divergences),
                "first_divergences": self.divergences[:5]}


CACHE: Optional[ReplayCache] = None
