"""A merged question-bank export (MERGED_ALL_QUESTIONS*.json) -> kb.source_question (D85).

    python -m backend.app.ingest.merged_questions load <file.json> [--dry-run]

The export is one JSON list keyed by the same ``question_id`` as the rows already in kb.source_question, with
``question``, ``answer``, ``solution``, ``question_type``, ``source_url`` and book provenance (``book_source``,
``source_author``, ``device``). It refreshes those fields; everything the bank knows that the export does not carry
(course, topic, week, Bloom, difficulty, the rest of ``extra``) is kept from the live row.

* An id the bank does not have yet is rejected (the export carries no course or topic to place it), reported.
* A live row an admin edited is left alone and counted as a conflict (origin precedence, CLAUDE.md 9.2).
* Rows absent from the export are not invalidated: the export is an update, not the whole source.
* ``answer_status`` becomes ``given`` when an answer arrives and ``verified`` is never downgraded.
* One ingest_run per load; loading the same file twice changes nothing. Old versions go to
  kb.source_question_history through the table's trigger. ``serve_verbatim`` is never set here.
After a load that changed answers or text, re-run ``python -m backend.app.ingest.hybrid_embed embed --only questions``:
only rows whose embedded text (topic + question) changed are re-embedded.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Optional

from pydantic import ValidationError

from backend.app.ingest.source_questions import QUESTION, SourceQuestion
from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import PgStore, WriteCounts

PARTITION = "question_bank"
SOURCE_KEY = "question_bank_merged"
_FIELDS = [f for f in SourceQuestion.model_fields]


def build(export: list[dict[str, Any]], live: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict]]:
    rows, rejects = [], []
    seen: set[str] = set()
    for n, r in enumerate(export, 1):
        qid = str(r.get("question_id") or "")
        if not qid or qid in seen:
            rejects.append({"row": n, "key": qid, "reason": "missing or duplicate question_id", "level": "reject"})
            continue
        seen.add(qid)
        old = live.get(qid)
        if old is None:
            rejects.append({"row": n, "key": qid, "reason": "not in kb.source_question (no course or topic to place it)",
                            "level": "reject"})
            continue
        row = {f: old.get(f) for f in _FIELDS}
        row["extra"] = dict(old.get("extra") or {})
        row["options"] = list(old.get("options") or [])
        text = (r.get("question") or "").strip()
        answer, solution = (r.get("answer") or "").strip(), (r.get("solution") or "").strip()
        row.update(question_text=text or (old.get("question_text") or ""), answer=answer, solution=solution,
                   question_type=r.get("question_type") or old.get("question_type"),
                   source_url=r.get("source_url") or old.get("source_url"))
        if old.get("answer_status") != "verified":
            row["answer_status"] = "given" if answer else "missing"
        prov = {k: r[k] for k in ("book_source", "source_author", "device") if r.get(k) not in (None, "")}
        row["extra"].update(prov)
        try:
            m = SourceQuestion.model_validate({k: v for k, v in row.items() if v is not None or k in ("extra",)})
        except ValidationError as e:
            rejects.append({"row": n, "key": qid, "reason": str(e.errors()[0].get("msg"))[:200], "level": "reject"})
            continue
        rows.append(m.model_dump())
    return rows, rejects


def load(store: PgStore, path: Path, *, dry_run: bool = False) -> dict[str, Any]:
    export = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(export, list):
        raise SystemExit(f"{path}: expected a JSON list of questions")
    c = store.conn()
    cols = ", ".join(f'"{f}"' for f in _FIELDS)
    live = {r["question_id"]: r for r in c.execute(
        f"SELECT {cols}, origin FROM kb.source_question WHERE invalid_at IS NULL")}
    run = Run(store, SOURCE_KEY, str(path), file_hash([path]), dry_run, origin="ingest")
    rows, rejects = build(export, live)
    run.rows_read = len(export)
    run.rejects += rejects
    counts = WriteCounts()
    # source_type stays as each row already has it: per kind of source, not per loader
    by_type: dict[str, list[dict[str, Any]]] = {}
    types = {r["question_id"]: t for r, t in ((r, r.get("source_type")) for r in c.execute(
        "SELECT question_id, source_type FROM kb.source_question WHERE invalid_at IS NULL"))}
    for row in rows:
        by_type.setdefault(types.get(row["question_id"]) or "institute", []).append(row)
    with c.transaction(force_rollback=dry_run):
        for st, part in by_type.items():
            store._upsert(c, QUESTION, part, counts, origin="ingest", run_id=run.id, source_type=st, full=False)
    out = run.finish(counts)
    out["kb_rebuilt"] = ({"partition": PARTITION, "source_key": SOURCE_KEY, "by_table": counts.by_table}
                         if counts.changed and not dry_run else None)
    return out


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.ingest.merged_questions")
    ap.add_argument("cmd", choices=["load"])
    ap.add_argument("file", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    store = PgStore(database_url())
    try:
        r = load(store, a.file, dry_run=a.dry_run)
    finally:
        store.close()
    print(f"{SOURCE_KEY}: read {r['rows_read']} +{r['inserted']} ~{r['updated']} ={r['unchanged']} "
          f"conflicts {r['conflicts']} rejected {r['rejected']} ({r['status']}{', dry run' if a.dry_run else ''}, "
          f"run {r['run_id']})")
    for x in r["rejects"][:20]:
        print(f"  reject row {x['row']} {x['key']}: {x['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
