"""Correct catalogue course titles (typos, OCR-split words, placeholders) and backfill question course titles.

    python -m backend.app.ingest.titles --dry-run     # what would change; nothing written
    python -m backend.app.ingest.titles               # data/seed/catalogue/title_fixes.json

Each fix is ``{code, from, to, why}`` and applies only while the title still equals ``from``, so loading the file
twice changes nothing and a title someone corrected differently is left alone (reported as skipped). Only the title
field changes; a row keeps its origin (an admin row stays admin) and the history trigger keeps the old version.

  kb.catalogue_course.title   ``from`` -> ``to``; ``extra.title_fix`` records the old title and why
  kb.course.title             the engine's copy: it holds the catalogue title, title-cased when the catalogue's is
                              upper case (engine_courses._title), so ``_title(from)`` -> ``_title(to)``
  kb.source_question          an empty course_title is filled from the (corrected) catalogue or NPTEL title

The derived indexes that show titles (kb.entity_search, kb.concept) are rebuilt afterwards by their own builders
(``make search-index``, ``make onboarding-index``), which use no model. One ``ingest.ingest_run`` (entity
'catalogue_titles'). The catalogue loader (courses.py) applies the same file, so a full reload keeps the fixes.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Optional

from psycopg.types.json import Jsonb

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import PgStore, WriteCounts

from .courses import CONFIG, REPO, _rel
from .engine_courses import _title

ENTITY = "catalogue_titles"


def default_file() -> Path:
    return REPO / json.loads(CONFIG.read_text(encoding="utf-8"))["title_fixes"]


def read_fixes(path: Path) -> list[dict[str, str]]:
    return json.loads(path.read_text(encoding="utf-8"))["fixes"]


def apply_to_catalogue(rows: list[dict[str, Any]], path: Path) -> int:
    """The catalogue loader's hook: correct titles in freshly read catalogue rows (same rule as below)."""
    by_code = {r["code"]: r for r in rows}
    n = 0
    for f in read_fixes(path):
        r = by_code.get(f["code"])
        if r is not None and r["title"] == f["from"]:
            r["title"] = f["to"]
            r["extra"] = {**r["extra"], "title_fix": {"from": f["from"], "why": f["why"], "source": _rel(path)}}
            n += 1
    return n


def load(store: PgStore, path: Path, dry_run: bool = False) -> dict[str, Any]:
    run = Run(store, ENTITY, _rel(path), file_hash([path]), dry_run, origin="ingest")
    fixes = read_fixes(path)
    run.rows_read = len(fixes)
    counts = WriteCounts()
    out: dict[str, Any] = {}
    c = store.conn()
    try:
        with c.transaction(force_rollback=dry_run):
            cat = eng = 0
            for i, f in enumerate(fixes):
                code, old, new = f["code"], f["from"], f["to"]
                cur = c.execute("SELECT title FROM kb.catalogue_course WHERE code = %s AND invalid_at IS NULL",
                                (code,)).fetchone()
                if cur is None:
                    run.rejects.append({"row": i, "key": code, "reason": "not in the catalogue"})
                    continue
                if cur["title"] == new:
                    counts.add("kb.catalogue_course", "unchanged")
                elif cur["title"] != old:
                    run.rejects.append({"row": i, "key": code, "reason": f"title is now {cur['title']!r}, not 'from'"})
                    continue
                else:
                    c.execute("UPDATE kb.catalogue_course SET title = %s, extra = extra || %s WHERE code = %s AND "
                              "invalid_at IS NULL", (new, Jsonb({"title_fix": {"from": old, "why": f["why"],
                                                                                "source": _rel(path)}}), code))
                    counts.add("kb.catalogue_course", "updated")
                    cat += 1
                # the engine's copy, in whichever casing it holds
                r = c.execute("UPDATE kb.course SET title = CASE WHEN title = %s THEN %s ELSE %s END "
                              "WHERE code = %s AND invalid_at IS NULL AND title IN (%s, %s)",
                              (old, new, _title(new), code, old, _title(old)))
                eng += r.rowcount
                counts.add("kb.course", "updated") if r.rowcount else None
            # questions whose course title is empty take the (now corrected) catalogue or NPTEL title
            q_cat = c.execute(
                "UPDATE kb.source_question sq SET course_title = cc.title FROM kb.catalogue_course cc "
                "WHERE sq.invalid_at IS NULL AND btrim(sq.course_title) = '' AND sq.course_kind = 'catalogue' "
                "AND cc.code = sq.course_ref AND cc.invalid_at IS NULL AND btrim(cc.title) <> ''").rowcount
            q_npt = c.execute(
                "UPDATE kb.source_question sq SET course_title = nc.title FROM kb.nptel_course nc "
                "WHERE sq.invalid_at IS NULL AND btrim(sq.course_title) = '' AND sq.course_kind = 'nptel' "
                "AND nc.course_id = sq.course_ref AND nc.invalid_at IS NULL AND btrim(nc.title) <> ''").rowcount
            for _ in range(q_cat + q_npt):
                counts.add("kb.source_question", "updated")
            out = {"catalogue_titles": cat, "engine_titles": eng, "questions_catalogue": q_cat,
                   "questions_nptel": q_npt}
    except Exception as e:  # noqa: BLE001  recorded on the run; the transaction rolled back
        return {**run.finish(counts, failed=f"{type(e).__name__}: {e}"), **out}
    return {**run.finish(counts), **out}


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url
    from backend.app.db.migrate import migrate

    ap = argparse.ArgumentParser(prog="backend.app.ingest.titles")
    ap.add_argument("--file", type=Path, default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    url = database_url()
    migrate(url)
    store = PgStore(url)
    try:
        r = load(store, (a.file or default_file()).resolve(), dry_run=a.dry_run)
    finally:
        store.close()
    print(f"{ENTITY} run {r['run_id']} {r['status']}{' (dry run)' if a.dry_run else ''}: fixes {r['rows_read']}  "
          f"catalogue {r.get('catalogue_titles')}  engine {r.get('engine_titles')}  questions "
          f"{r.get('questions_catalogue')} catalogue + {r.get('questions_nptel')} nptel  skipped {r['rejected']}")
    for x in r["rejects"][:20]:
        print(f"  skipped row {x['row']} {x['key']}: {x['reason']}")
    return 0 if r["status"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
