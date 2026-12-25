"""One seeded database (repository conftest: `make reset` once per run) with a concept index built from small
bag-of-words vectors, so the vector path runs with no embedding model. Shared by the onboarding DB tests: they only
add sessions and new students, never edit seeds."""
from __future__ import annotations

import hashlib
import re

import psycopg
import pytest
from psycopg.rows import dict_row

DIMS = 64
MODEL = "test/bow"
STOP = {"and", "or", "the", "of", "a", "an", "to", "in", "for", "with", "on", "at", "by", "want", "enjoys", "be"}


def bow(text: str) -> list[float]:
    v = [0.0] * DIMS
    for t in re.findall(r"[a-z]+", (text or "").lower()):
        if t in STOP or len(t) < 3:
            continue
        t = t[:6]  # crude stem, so "robotics" and "robots" share a bucket
        v[int(hashlib.sha1(t.encode()).hexdigest(), 16) % DIMS] += 1.0
    return v


def write_vectors(url: str) -> int:
    n = 0
    with psycopg.connect(url, row_factory=dict_row, autocommit=True) as c:
        rows = c.execute("SELECT entity_ref, label, aliases FROM kb.entity_search").fetchall()
        with c.cursor().copy("COPY kb.entity_embedding (entity_ref, model, text_hash, dims, vector) FROM STDIN") as cp:
            for r in rows:
                v = bow(" ".join([r["label"], *(r["aliases"] or [])]))
                if any(v):
                    cp.write_row((r["entity_ref"], MODEL, "x", DIMS, v))
                    n += 1
        sigs = c.execute("SELECT signal_id, text FROM kb.career_signal WHERE invalid_at IS NULL").fetchall()
        with c.cursor().copy("COPY kb.career_embedding (owner_kind, owner_id, model, text_hash, dims, vector) "
                             "FROM STDIN") as cp:
            for r in sigs:
                v = bow(r["text"])
                if any(v):
                    cp.write_row(("signal", r["signal_id"], MODEL, "x", DIMS, v))
                    n += 1
    return n


INDEX_CFG = {"model": MODEL, "neighbors_per_kind": 6, "sim_lo": 0.2, "sim_hi": 0.9,
             "curated": {"essential": 0.8, "optional": 0.6}}


@pytest.fixture(scope="session")
def onb_url(seeded_dbs):
    url = seeded_dbs.new_seeded()
    write_vectors(url)
    from onboarding.similarity import build_index
    out = build_index(url, cfg=INDEX_CFG)
    assert out["edges"] > 0
    yield url
    seeded_dbs.drop(url)


@pytest.fixture
def conn(onb_url):
    with psycopg.connect(onb_url, row_factory=dict_row, autocommit=True) as c:
        yield c


@pytest.fixture
def svc(onb_url):
    from datetime import datetime, timezone

    from onboarding.service import OnboardingService
    s = OnboardingService(onb_url, clock=lambda: datetime(2026, 11, 26, 10, 0, tzinfo=timezone.utc))
    yield s
    s.close()
