"""Embed the text that hybrid search ranks by meaning, beyond the entity index (migration 0030, D-HS1).

    python -m backend.app.ingest.hybrid_embed status            # what is embedded and what is pending, no calls
    python -m backend.app.ingest.hybrid_embed embed [--only rules,questions,memory]

Targets:
  rules      kb.rule (current versions)                -> kb.text_embedding  owner_kind 'rule'
  questions  kb.source_question (current versions)     -> kb.text_embedding  owner_kind 'question'
  memory     orchestrator.episode                      -> orchestrator.memory_embedding
             (facts are in mem0, which embeds each one when it is saved)
Courses, topics, goals and skills are already in kb.entity_embedding (``search_index embed``).

Vectors come only through LiteLLM with the KB's one embedder and model (D24, D61: openai/text-embedding-3-small at
768 dimensions). A pass is idempotent: text whose sha256 is unchanged is skipped, so a rerun costs only new or
changed rows. A provider failure stops the pass and leaves the rest pending; search then simply has no vector leg.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from typing import Any, Callable, Iterable, Optional

import psycopg
from psycopg.rows import dict_row

Embedder = Callable[[list[str]], list[list[float]]]
# a question's stem past this is worked data or figures, not what it is about; it also bounds tokens per call
QUESTION_CHARS = 1500
# facts whose text was erased by forget (stores.py REDACTED) or that are no longer live get no vector


def text_hash(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- what each target embeds
def rule_texts(c: psycopg.Connection) -> list[tuple[str, str]]:
    return [(r["rule_id"], " ".join(x for x in (r["rule_id"].replace("-", " "), r["text"]) if x).strip())
            for r in c.execute("SELECT rule_id, text FROM kb.rule WHERE invalid_at IS NULL ORDER BY rule_id")]


def question_texts(c: psycopg.Connection) -> list[tuple[str, str]]:
    out = []
    for r in c.execute("SELECT question_id, topic, subtopic, question_text FROM kb.source_question "
                       "WHERE invalid_at IS NULL ORDER BY question_id"):
        head = " / ".join(x for x in (r["topic"], r["subtopic"]) if x)
        body = (r["question_text"] or "")[:QUESTION_CHARS]
        t = f"{head}. {body}".strip(" .") if head else body.strip()
        if t:
            out.append((str(r["question_id"]), t))
    return out


def memory_texts(c: psycopg.Connection) -> list[tuple[str, str, str, str]]:
    """(student_id, owner_kind, owner_id, text) for each episode: summary plus topic hints, the same text stores.py
    matches lexically. Facts are not here: mem0 embeds each one when it is saved (D111)."""
    out = []
    for r in c.execute("SELECT student_id, episode_id, doc FROM orchestrator.episode ORDER BY episode_id"):
        d = r["doc"] or {}
        t = " ".join([d.get("summary") or "", *[str(h) for h in (d.get("topic_hints") or [])]]).strip()
        if t:
            out.append((r["student_id"], "episode", r["episode_id"], t))
    return out


# ---------------------------------------------------------------- passes
def _batches(xs: list[Any], n: int) -> Iterable[list[Any]]:
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def embed_kb(c: psycopg.Connection, kind: str, items: list[tuple[str, str]], embedder: Embedder, model: str,
             batch: int, log: Callable[[str], None] = print) -> dict[str, Any]:
    have = {r["owner_id"]: r["text_hash"] for r in c.execute(
        "SELECT owner_id, text_hash FROM kb.text_embedding WHERE owner_kind = %s AND model = %s", (kind, model))}
    todo = [(oid, t) for oid, t in items if have.get(oid) != text_hash(t)]
    done, error = 0, None
    for chunk in _batches(todo, batch):
        try:
            vecs = embedder([t for _, t in chunk])
        except Exception as e:  # noqa: BLE001  provider down: leave the rest pending
            error = f"{type(e).__name__}: {str(e)[:200]}"
            break
        with c.transaction():
            with c.cursor() as cur:
                cur.executemany(
                    "INSERT INTO kb.text_embedding (owner_kind, owner_id, model, text_hash, dims, vector) "
                    "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (owner_kind, owner_id, model) DO UPDATE SET "
                    "text_hash = EXCLUDED.text_hash, dims = EXCLUDED.dims, vector = EXCLUDED.vector, "
                    "embedded_at = now()",
                    [(kind, oid, model, text_hash(t), len(v), [float(x) for x in v]) for (oid, t), v in zip(chunk, vecs)])
        done += len(chunk)
        if done % (batch * 20) == 0:
            log(f"  {kind}: {done}/{len(todo)}")
    # a source row that is gone (invalidated) keeps no vector
    live = [oid for oid, _ in items]
    gone = c.execute("DELETE FROM kb.text_embedding WHERE owner_kind = %s AND model = %s AND NOT (owner_id = ANY(%s))",
                     (kind, model, live)).rowcount
    return {"target": kind, "rows": len(items), "embedded": done, "unchanged": len(items) - len(todo),
            "pending": len(todo) - done, "removed": gone, "error": error}


def embed_memory(c: psycopg.Connection, items: list[tuple[str, str, str, str]], embedder: Embedder, model: str,
                 batch: int) -> dict[str, Any]:
    have = {(r["owner_kind"], r["owner_id"]): r["text_hash"] for r in c.execute(
        "SELECT owner_kind, owner_id, text_hash FROM orchestrator.memory_embedding WHERE model = %s", (model,))}
    todo = [x for x in items if have.get((x[1], x[2])) != text_hash(x[3])]
    done, error = 0, None
    for chunk in _batches(todo, batch):
        try:
            vecs = embedder([x[3] for x in chunk])
        except Exception as e:  # noqa: BLE001
            error = f"{type(e).__name__}: {str(e)[:200]}"
            break
        with c.transaction():
            with c.cursor() as cur:
                cur.executemany(
                    "INSERT INTO orchestrator.memory_embedding (student_id, owner_kind, owner_id, model, text_hash, "
                    "dims, vector) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (owner_kind, owner_id, model) "
                    "DO UPDATE SET student_id = EXCLUDED.student_id, text_hash = EXCLUDED.text_hash, "
                    "dims = EXCLUDED.dims, vector = EXCLUDED.vector, embedded_at = now()",
                    [(sid, kind, oid, model, text_hash(t), len(v), [float(x) for x in v])
                     for (sid, kind, oid, t), v in zip(chunk, vecs)])
        done += len(chunk)
    # forgotten or retracted facts and deleted episodes lose their vector (their text is gone, so must this be)
    keep = {(k, o) for _, k, o, _ in items}
    stale = [(r["owner_kind"], r["owner_id"]) for r in c.execute(
        "SELECT owner_kind, owner_id FROM orchestrator.memory_embedding WHERE model = %s", (model,))
        if (r["owner_kind"], r["owner_id"]) not in keep]
    for k, o in stale:
        c.execute("DELETE FROM orchestrator.memory_embedding WHERE owner_kind = %s AND owner_id = %s AND model = %s",
                  (k, o, model))
    return {"target": "memory", "rows": len(items), "embedded": done, "unchanged": len(items) - len(todo),
            "pending": len(todo) - done, "removed": len(stale), "error": error}


def status(conninfo: str, model: str) -> list[dict[str, Any]]:
    with psycopg.connect(conninfo, row_factory=dict_row, autocommit=True) as c:
        out = []
        for kind, fn in (("rule", rule_texts), ("question", question_texts)):
            items = fn(c)
            have = {r["owner_id"]: r["text_hash"] for r in c.execute(
                "SELECT owner_id, text_hash FROM kb.text_embedding WHERE owner_kind = %s AND model = %s",
                (kind, model))}
            fresh = sum(1 for oid, t in items if have.get(oid) == text_hash(t))
            out.append({"target": kind, "rows": len(items), "embedded": fresh, "pending": len(items) - fresh,
                        "chars_pending": sum(len(t) for oid, t in items if have.get(oid) != text_hash(t))})
        items = memory_texts(c)
        have = {(r["owner_kind"], r["owner_id"]): r["text_hash"] for r in c.execute(
            "SELECT owner_kind, owner_id, text_hash FROM orchestrator.memory_embedding WHERE model = %s", (model,))}
        fresh = sum(1 for x in items if have.get((x[1], x[2])) == text_hash(x[3]))
        out.append({"target": "memory", "rows": len(items), "embedded": fresh, "pending": len(items) - fresh})
        ent = c.execute("SELECT count(*) AS n, count(e.entity_ref) AS e FROM kb.entity_search s LEFT JOIN "
                        "kb.entity_embedding e ON e.entity_ref = s.entity_ref AND e.model = %s "
                        "WHERE s.entity_type <> 'resource'", (model,)).fetchone()
        out.append({"target": "entities (search_index embed)", "rows": ent["n"], "embedded": ent["e"],
                    "pending": ent["n"] - ent["e"]})
        return out


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url
    from backend.app.ingest.careers import CONFIG, embedding_model, litellm_embedder  # one KB embedder (D24)

    ap = argparse.ArgumentParser(prog="backend.app.ingest.hybrid_embed")
    ap.add_argument("cmd", choices=["status", "embed"])
    ap.add_argument("--only", default="rules,questions,memory")
    ap.add_argument("--batch", type=int, default=None)
    a = ap.parse_args(argv)
    url, model = database_url(), embedding_model()
    if a.cmd == "status":
        for r in status(url, model):
            print(json.dumps(r))
        return 0
    batch = a.batch or json.loads(CONFIG.read_text(encoding="utf-8"))["embedding"]["batch"]
    emb = litellm_embedder(model, "document")
    want = {x.strip() for x in a.only.split(",")}
    with psycopg.connect(url, row_factory=dict_row, autocommit=True) as c:
        if "rules" in want:
            print(json.dumps(embed_kb(c, "rule", rule_texts(c), emb, model, batch)))
        if "questions" in want:
            print(json.dumps(embed_kb(c, "question", question_texts(c), emb, model, batch)))
        if "memory" in want:
            print(json.dumps(embed_memory(c, memory_texts(c), emb, model, batch)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
