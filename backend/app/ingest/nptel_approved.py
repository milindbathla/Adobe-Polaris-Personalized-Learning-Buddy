"""The pre-approved MOOC / NPTEL course list: courses a student may take for credit transfer as open electives
(migration 0013, docs/DECISIONS.md D32).

    python -m backend.app.ingest.nptel_approved load [--dry-run]      (make nptel-approved)

Source: the list's PDF (``file`` in data/seed/nptel_approved/sources.json), a table of S. No., Dept., NPTEL Course
Id, Course Title, Hours/Weeks. Each row -> ``kb.nptel_approved_course`` keyed by (course_id, dept). Credits and slot
type are the list's rule from the seed config (9 institute credits, OE). Within one department a repeated course id
keeps the first row; the other titles go to ``extra.alt_titles`` and the run records a warning. A course id the NPTEL
catalogue lacks, or a title that differs from the catalogue's, is a warning, not a reject: the list is the authority
for approval, the catalogue for content.

Which engine topics an approved course covers is derived separately (``make nptel-topics``, kb.nptel_course_topic);
the recommender turns approved courses with covered topics into credit-eligible open courses (G2, OE slot).
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import Entity, PgStore, WriteCounts

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "data" / "seed" / "nptel_approved" / "sources.json"
PARTITION = "nptel_approved"
S = "scalar"

APPROVED = Entity("kb.nptel_approved_course", BaseModel, "course_id,dept", {
    "title": S, "hours": S, "weeks": S, "credits": S, "slot_type": S, "list_name": S, "row_no": S})

# "12 CSE 106102229 Advanced Computer Architecture 30/12" (the PDF sometimes drops the space before the hours)
ROW = re.compile(r"^\s*(\d+)\s+([A-Z]{2,5})\s+(\d{9})\s+(.+?)\s*(\d+)\s*/\s*(\d+)\s*$")
TITLE_MISMATCH = 0.6  # below this similarity the list's title and the catalogue's are reported


def read_rows(path: Path) -> list[tuple[str, ...]]:
    """Table rows as text, in list order. Header, footer and link lines do not match ROW."""
    from pypdf import PdfReader

    out = []
    for page in PdfReader(str(path)).pages:
        for line in (page.extract_text() or "").splitlines():
            m = ROW.match(line)
            if m:
                out.append(m.groups())
    return out


def clean_title(text: str, fixes: list[list[str]]) -> str:
    for pat, rep in fixes:
        text = re.sub(pat, rep, text)
    return text.strip()


def build(rows: list[tuple[str, ...]], cfg: dict[str, Any], catalogue: dict[str, str]
          ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """(table rows, warnings, summary). Pure: tested without a database."""
    kept: dict[tuple[str, str], dict[str, Any]] = {}
    warnings: list[dict[str, Any]] = []
    numbers = []
    for no, dept, cid, title, hours, weeks in rows:
        numbers.append(int(no))
        title = clean_title(title, cfg.get("text_fixes", []))
        key = (cid, dept)
        if key in kept:
            alt = kept[key]["extra"].setdefault("alt_titles", [])
            if title != kept[key]["title"] and title not in alt:
                alt.append(title)
            warnings.append({"row": int(no), "key": f"{cid}/{dept}",
                             "reason": f"repeated in the list (row {kept[key]['row_no']}); kept the first row"})
            continue
        kept[key] = {"course_id": cid, "dept": dept, "title": title, "hours": int(hours), "weeks": int(weeks),
                     "credits": int(cfg["credits"]), "slot_type": cfg["slot_type"], "list_name": cfg["list_name"],
                     "row_no": int(no), "extra": {}, "ord": len(kept)}
        if cid not in catalogue:
            warnings.append({"row": int(no), "key": cid,
                             "reason": "pending_reference: not in the NPTEL catalogue (kb.nptel_course)"})
        elif difflib.SequenceMatcher(None, title.lower(), catalogue[cid].lower()).ratio() < TITLE_MISMATCH:
            warnings.append({"row": int(no), "key": cid,
                             "reason": f"title differs from the NPTEL catalogue ({catalogue[cid]!r})"})
    gaps = sorted(set(range(1, max(numbers, default=0) + 1)) - set(numbers))
    if gaps:  # a row the parser could not read must not vanish silently
        warnings.append({"row": None, "key": "rows", "reason": f"list rows not read from the PDF: {gaps}"})
    summary = {"rows": len(rows), "courses": len({k[0] for k in kept}), "listings": len(kept),
               "cross_listed": len(kept) - len({k[0] for k in kept}), "missing_row_numbers": gaps}
    return list(kept.values()), warnings, summary


def load(store: PgStore, *, config: Path = CONFIG, repo: Path = REPO, dry_run: bool = False) -> dict[str, Any]:
    cfg = json.loads(config.read_text(encoding="utf-8"))
    path = repo / cfg["file"]
    out: dict[str, Any] = {"missing": [], "summary": {}, "run": None, "kb_rebuilt": None}
    if not path.exists():
        # the PDF is not in the repository: the committed rows (approved_courses.json, D61) stand in for it
        seed = config.parent / SEED_FILE
        if not seed.exists():
            out["missing"].append(cfg["file"])
            return out
        return _load_seed(store, cfg, seed, config, out, dry_run)
    run = Run(store, cfg["source_key"], cfg["file"], file_hash([path, config]), dry_run, origin="ingest")
    try:
        rows = read_rows(path)
    except Exception as e:  # noqa: BLE001  an unreadable file fails the run, recorded, not a crash
        run.rejects.append({"row": None, "key": cfg["source_key"], "reason": f"cannot read source: {e}"})
        out["run"] = run.finish(WriteCounts(), failed=str(e))
        return out
    c = store.conn()
    catalogue = {r["course_id"]: r["title"] for r in c.execute(
        "SELECT course_id, title FROM kb.nptel_course WHERE invalid_at IS NULL")}
    table, warnings, summary = build(rows, cfg, catalogue)
    run.rows_read = len(rows)
    run.rejects += warnings
    counts = WriteCounts()
    with c.transaction(force_rollback=dry_run):
        # the partition owns this table: a course dropped from a new list is invalidated, never deleted
        store._upsert(c, APPROVED, table, counts, origin="ingest", run_id=run.id, source_type="institute",
                      full=bool(table))
    out["run"] = run.finish(counts)
    out["summary"] = summary
    if counts.changed and not dry_run:
        out["kb_rebuilt"] = {"partition": PARTITION, "by_table": counts.by_table}
    return out


SEED_FILE = "approved_courses.json"


def _load_seed(store: PgStore, cfg: dict[str, Any], seed: Path, config: Path, out: dict[str, Any],
               dry_run: bool) -> dict[str, Any]:
    """The list's rows as committed (exported from a database that had loaded the PDF): same table, same
    idempotent upsert and invalidation as a PDF load, recorded as an ingest run whose source is the seed file."""
    data = json.loads(seed.read_text(encoding="utf-8"))
    rel = str(seed.relative_to(REPO)).replace("\\", "/") if seed.is_relative_to(REPO) else str(seed)
    run = Run(store, cfg["source_key"], rel, file_hash([seed, config]), dry_run, origin="ingest")
    table = []
    for i, r in enumerate(data.get("rows") or []):
        if not r.get("course_id") or not r.get("dept"):
            run.rejects.append({"row": i, "key": cfg["source_key"], "reason": "row without course_id / dept"})
            continue
        table.append({"course_id": str(r["course_id"]), "dept": str(r["dept"]), "title": r.get("title"),
                      "hours": r.get("hours"), "weeks": r.get("weeks"), "credits": r.get("credits", cfg.get("credits")),
                      "slot_type": r.get("slot_type", cfg.get("slot_type")),
                      "list_name": r.get("list_name", cfg.get("list_name")), "row_no": r.get("row_no"),
                      "extra": dict(r.get("extra") or {}), "ord": r.get("ord", i)})
    run.rows_read = len(data.get("rows") or [])
    counts = WriteCounts()
    c = store.conn()
    with c.transaction(force_rollback=dry_run):
        store._upsert(c, APPROVED, table, counts, origin="ingest", run_id=run.id, source_type="institute",
                      full=bool(table))
    out["run"] = run.finish(counts)
    out["summary"] = {"rows": len(table), "source": "seed (PDF not present)"}
    if counts.changed and not dry_run:
        out["kb_rebuilt"] = {"partition": PARTITION, "by_table": counts.by_table}
    return out


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.ingest.nptel_approved")
    ap.add_argument("cmd", choices=["load"])
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    store = PgStore(database_url())
    try:
        out = load(store, dry_run=a.dry_run)
    finally:
        store.close()
    r = out["run"]
    if r is None:
        print(f"source missing: {out['missing']}")
        return 1
    print(f"approved list: +{r['inserted']} ~{r['updated']} ={r['unchanged']} -{r['invalidated']} "
          f"warnings {r['rejected']} ({r['status']}) {out['summary']}")
    for w in r["rejects"]:
        print(f"  row {w['row']} {w['key']}: {w['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
