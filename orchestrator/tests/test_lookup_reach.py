"""Lookup reach (D91): does retrieval reach the KB row that answers each question? Retrieval only, offline: the
ask_type is given, so this measures table selection and matching, not classification or wording. A failure here
means the data was there and the lookup went to the wrong table, link or filter."""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from agent_gateway.knowledge_tools import RetrievalKB
from orchestrator.retrieval.db import KBReader
from orchestrator.retrieval.models import StudentContext
from orchestrator.retrieval.service import Retrieval

from .conftest import SID

DATA = json.loads((Path(__file__).parent / "data" / "lookup_reach.json").read_text(encoding="utf-8"))["items"]
IST = ZoneInfo("Asia/Kolkata")
MIN_REACH = 0.9  # share of cases (not marked as known gaps) whose answer row must come back


def _reached(it: dict, res) -> bool:
    ids = [c.fact_id for c in res.cards]
    text = " ".join(c.text for c in res.cards)
    return (any(f.startswith(p) for p in it.get("ids", []) for f in ids)
            or any(t.lower() in text.lower() for t in it.get("text", [])))


def test_lookups_reach_the_rows_that_answer(kb_db_url, record):
    # the KB view the chat agent's knowledge.answer tool gives the retrieval (agent_gateway/knowledge_tools.py)
    ret = Retrieval(KBReader(kb_db_url), kb=RetrievalKB())
    ctx = StudentContext(student_id=SID, programme_id="BTECH_CHE", dept="CHE", current_term="2026-27-EVEN")
    misses, gaps_fixed, by_type = [], [], {}
    for it in DATA:
        now = datetime.fromisoformat(it.get("now", "2027-02-15")).replace(hour=10, tzinfo=IST)
        res = ret.answer(ctx, it["q"], ask_type=it["ask_type"], rule_topic=it.get("rule_topic"), subject_texts=it.get("subjects", []), now=now)
        ok = _reached(it, res)
        hit, n = by_type.get(it["ask_type"], (0, 0))
        by_type[it["ask_type"]] = (hit + ok, n + 1)
        if it.get("gap"):
            if ok:
                gaps_fixed.append(it["q"])
            continue
        if not ok:
            misses.append({"q": it["q"], "want": it.get("ids") or it.get("text"),
                           "got": [c.fact_id for c in res.cards][:5], "empty": res.empty_reason,
                           "tools": [(t["tool"], t.get("rows"), t.get("empty"), t.get("tried"))
                                     for t in res.tool_calls]})
    counted = [it for it in DATA if not it.get("gap")]
    reach = 1 - len(misses) / max(len(counted), 1)
    record("reach", round(reach, 3))
    record("by_ask_type", {k: f"{h}/{n}" for k, (h, n) in sorted(by_type.items())})
    record("misses", misses)
    if os.getenv("LOOKUP_REACH_DUMP"):  # the full miss list, for working through it
        Path(os.environ["LOOKUP_REACH_DUMP"]).write_text(json.dumps({"reach": reach, "misses": misses}, indent=1,
                                                                    default=str))
    ret.reader.close()
    assert not gaps_fixed, f"marked as a known gap but now reached, remove 'gap': {gaps_fixed}"
    assert reach >= MIN_REACH and not misses, misses
