"""Retrieval evaluation on the labelled question set (build plan R6), offline, through knowledge.answer: the gateway
tool the chat agent's knowledge skill calls (agent_gateway/knowledge_tools.py). Given the labelled ask_type (the model
chooses it), measures answer content in the returned lines, and the latency of one call. Each question is
independent: the tool keeps no conversation state (the chat agent does)."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from agent_gateway.knowledge_tools import KnowledgeBridge, RetrievalKB
from orchestrator.retrieval.db import KBReader
from orchestrator.retrieval.service import Retrieval
from recommendation_system.src.service import RecommendationService

from .conftest import ROOT, SID

DATA = json.loads((Path(__file__).parent / "data" / "labelled_queries.json").read_text(encoding="utf-8"))["items"]


# offers the chat agent composes around the facts (the old kernel's composer did): not the tool's job
AGENT_WORDS = {"study block"}


def _text(out: dict) -> str:
    ask = ""
    if out.get("ambiguous"):  # the knowledge skill asks with these options
        ask = "Which do you mean: " + ", ".join(o["label"] for o in out["ambiguous"]["options"]) + "?"
    return "\n".join([out.get("lead") or "", *(f["text"] for f in out["facts"]), out.get("empty_text") or "", ask])


def test_labelled_questions(tmp_path, kb_db_url, record):
    """Answer right on 90%+ with the labelled ask_type; choosing the ask_type is the model's job, measured live."""
    rec_dir = tmp_path / "rec"
    shutil.copytree(ROOT / "recommendation_system" / "data", rec_dir)
    shutil.copytree(ROOT / "data" / "student_state" / "samples" / "recommendation", rec_dir / "students")
    bridge = KnowledgeBridge(RecommendationService(str(rec_dir)))
    bridge._retrieval = Retrieval(KBReader(kb_db_url), kb=RetrievalKB())
    ans_hits = 0
    misses, call_ms = [], []
    for it in DATA:
        t0 = time.perf_counter()
        out = bridge.answer({"student_id": SID, "question": it["text"], "ask_type": it["ask_type"] or None,
                              "rule_topic": it.get("rule_topic"),
                              **{k: it[k] for k in ("subjects", "parity", "explain", "provider", "scope", "kind")
                                 if k in it}})
        call_ms.append(round((time.perf_counter() - t0) * 1000))
        text = _text(out)
        ok = all(s in text for s in it.get("all", []) if s not in AGENT_WORDS) and (not it.get("any") or any(s in text for s in it["any"]))
        ans_hits += ok
        if not ok:
            misses.append({"text": it["text"], "want": it.get("all") or it.get("any"), "reply": text[:300]})
    bridge._retrieval.reader.close()
    ans_acc = ans_hits / len(DATA)
    p95 = sorted(call_ms)[int(0.95 * (len(call_ms) - 1))]
    record("answer_accuracy", round(ans_acc, 3))
    record("call_p95_ms", p95)
    record("misses", misses)
    assert ans_acc >= 0.9, misses
