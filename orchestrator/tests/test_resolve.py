"""Entity resolution over the Postgres entity index (build plan R1): labelled mentions, decisions, latency."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from orchestrator.retrieval.resolve import resolve_entity

DATA = json.loads((Path(__file__).parent / "data" / "labelled_mentions.json").read_text(encoding="utf-8"))["items"]


def _run(reader, it):
    return resolve_entity(reader, it["text"], it.get("types"), type_priority=it.get("type_priority", ()),
                          prefer_refs=it.get("prefer_refs", ()), prefer_dept=it.get("prefer_dept"))


def _ok(it, res) -> bool:
    if it["expect"] in ("AMBIGUOUS", "NO_MATCH"):
        offered = {c.entity_ref for c in res.candidates}
        return res.decision == it["expect"] and set(it.get("among", [])) <= offered
    return res.decision == "RESOLVED" and res.candidates[0].entity_ref == it["expect"]


def _loaded(items, partitions):
    """Labels whose answer depends on a source partition (``needs``) count only when it is ingested."""
    return [it for it in items if it.get("needs") in (None, *partitions)]


def test_labelled_mentions_are_resolved_or_asked_and_never_wrong_with_confidence(kb_reader, kb_partitions, record):
    """95% or more right (entity, or the right 'ask'); zero confidently wrong."""
    misses, wrong_confident = [], []
    data = _loaded(DATA, kb_partitions)
    record("skipped_not_ingested", len(DATA) - len(data))
    for it in data:
        res = _run(kb_reader, it)
        if not _ok(it, res):
            got = [(c.entity_ref, c.score) for c in res.candidates[:3]]
            misses.append({"text": it["text"], "expect": it["expect"], "decision": res.decision, "got": got})
            if res.decision == "RESOLVED" and it["expect"] != "NO_MATCH":
                wrong_confident.append(misses[-1])
            elif res.decision == "RESOLVED" and it["expect"] == "NO_MATCH":
                wrong_confident.append(misses[-1])
    acc = 1 - len(misses) / len(data)
    record("accuracy", round(acc, 3))
    record("n", len(data))
    record("misses", misses)
    assert not wrong_confident, wrong_confident
    assert acc >= 0.95, misses


@pytest.mark.parametrize("group", sorted({it["group"] for it in DATA}))
def test_each_group_has_no_confident_error(kb_reader, kb_partitions, group):
    for it in [x for x in _loaded(DATA, kb_partitions) if x["group"] == group]:
        res = _run(kb_reader, it)
        if res.decision == "RESOLVED":
            assert res.candidates[0].entity_ref == it["expect"], (it, [c.entity_ref for c in res.candidates[:3]])


def test_resolution_is_deterministic(kb_reader):
    for it in DATA[:20]:
        a, b = _run(kb_reader, it), _run(kb_reader, it)
        assert a.model_dump() == b.model_dump()


def test_p95_latency_is_under_50ms(kb_reader, record):
    _run(kb_reader, DATA[0])  # warm the connection
    ms = []
    for it in DATA:
        t = time.perf_counter()
        _run(kb_reader, it)
        ms.append((time.perf_counter() - t) * 1000)
    p95 = sorted(ms)[int(0.95 * (len(ms) - 1))]
    record("p95_ms", round(p95, 1))
    assert p95 < 50


def test_embedding_step_runs_only_when_vectors_exist(kb_reader):
    """No vectors under this model: the embedder is never called (no provider spend)."""
    calls = []

    def embedder(texts):
        calls.append(texts)
        return [[1.0, 0.0] for _ in texts]

    res = resolve_entity(kb_reader, "zzqx unknown thing", embedder=embedder, model="test/none")
    assert res.decision == "NO_MATCH" and calls == []
