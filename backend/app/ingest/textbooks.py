"""Fill the textbooks of catalogue courses whose PDF entry lists none, from a curated supplement.

    python -m backend.app.ingest.textbooks --dry-run     # counts, conflicts and rejects; nothing written
    python -m backend.app.ingest.textbooks               # data/seed/catalogue/textbooks_supplement.json
    python -m backend.app.ingest.textbooks --file other.json

The supplement is ``[{course_code, title, dept, textbooks}]``. Only ``kb.catalogue_course.textbooks`` changes, and
only where it is empty: a reading list from the catalogue PDF always wins. Each changed row gets a new version (the
history trigger keeps the old one), ``extra.textbooks_source`` names the file, and its source_type is left as it
was. One ``ingest.ingest_run`` (entity 'catalogue_textbooks'); loading the same file twice changes nothing.

A row an admin edited is not replaced (CLAUDE.md 9.2), but its empty textbooks field is filled in place: only that
field and ``extra.textbooks_source`` change, the row keeps origin 'admin' and every field the admin set, and the
history trigger keeps the old version (user decision, D102). An admin row whose textbooks are not empty is untouched.

This is a narrow load on purpose: the full catalogue loader (courses.py) rebuilds every catalogue row from the PDF
files, and reads the same supplement (``textbooks_supplement`` in its sources.json), so a later full reload keeps
these textbooks.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import ADMIN_ORIGINS, PgStore, WriteCounts

from .courses import COURSE, CONFIG, REPO, _rel

ENTITY = "catalogue_textbooks"


def default_file() -> Path:
    return REPO / json.loads(CONFIG.read_text(encoding="utf-8"))["textbooks_supplement"]


def load(store: PgStore, path: Path, dry_run: bool = False) -> dict[str, Any]:
    run = Run(store, ENTITY, _rel(path), file_hash([path]), dry_run, origin="ingest")
    supplement = json.loads(path.read_text(encoding="utf-8"))
    run.rows_read = len(supplement)
    c = store.conn()
    live = {r["code"]: r for r in c.execute(
        "SELECT * FROM kb.catalogue_course WHERE invalid_at IS NULL AND code = ANY(%s)",
        ([str(x.get("course_code") or "") for x in supplement],)).fetchall()}
    cols = ["code"] + list(COURSE.columns) + ["extra", "ord"]
    by_source: dict[str, list[dict[str, Any]]] = defaultdict(list)
    admin_fill: list[tuple[str, str]] = []
    kept = 0
    for i, rec in enumerate(supplement):
        code, text = str(rec.get("course_code") or "").strip(), str(rec.get("textbooks") or "").strip()
        old = live.get(code)
        if old is None or not text:
            run.rejects.append({"row": i, "key": code, "reason": "not in the catalogue" if old is None else "no textbooks"})
            continue
        if (old["textbooks"] or "").strip() and old["textbooks"].strip() != text:
            kept += 1  # the catalogue's own list wins
            continue
        if old["origin"] in ADMIN_ORIGINS:
            if not (old["textbooks"] or "").strip():
                admin_fill.append((code, text))
            continue
        row = {k: old[k] for k in cols}
        row["textbooks"] = text
        row["extra"] = {**(old["extra"] or {}), "textbooks_source": _rel(path)}
        by_source[old["source_type"]].append(row)
    counts = WriteCounts()
    try:
        with c.transaction(force_rollback=dry_run):
            for source_type, rows in by_source.items():
                # not a full load: courses missing from the supplement are left alone
                store._upsert(c, COURSE, rows, counts, origin="ingest", run_id=run.id, source_type=source_type,
                              full=False)
            for code, text in admin_fill:  # field-level fill; origin and the admin's other fields stay
                c.execute("UPDATE kb.catalogue_course SET textbooks = %s, extra = extra || %s::jsonb "
                          "WHERE code = %s AND invalid_at IS NULL AND textbooks = ''",
                          (text, json.dumps({"textbooks_source": _rel(path)}), code))
                counts.add(COURSE.table, "updated")
    except Exception as e:  # noqa: BLE001  recorded on the run, nothing half-written
        return {**run.finish(counts, failed=f"{type(e).__name__}: {e}"), "kept_catalogue_lists": kept}
    return {**run.finish(counts), "kept_catalogue_lists": kept}


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url
    from backend.app.db.migrate import migrate

    ap = argparse.ArgumentParser(prog="backend.app.ingest.textbooks")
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
    print(f"{ENTITY} run {r['run_id']} {r['status']}{' (dry run)' if a.dry_run else ''}: read {r['rows_read']}"
          f"  +{r['inserted']} ~{r['updated']} ={r['unchanged']} conflicts {r['conflicts']} rejected {r['rejected']}"
          f"  kept catalogue lists {r['kept_catalogue_lists']}")
    for x in r["rejects"][:10]:
        print(f"  reject row {x['row']} {x['key']}: {x['reason']}")
    return 0 if r["status"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
