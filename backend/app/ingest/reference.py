"""Global reference data -> kb (migration 0015; docs/DATA_SCOPE.md change 1; decisions D34, D35).

    python -m backend.app.ingest.reference load [--dry-run]      (make reference; make reset runs it)

Four partitions, one ingest run each:

- ``rulebook``          data/iit_ug_rules.json -> kb.rulebook, kb.rule, kb.rule_vocabulary
- ``offerings``         data/kb/offerings/offerings_*.json -> kb.offering (no meeting days, times or rooms: D35)
- ``academic_calendar`` data/kb/calendar/academic_calendar.json -> kb.academic_event
- ``competitive_exams`` data/seed/competitive_exams/competitive_exams.json -> kb.competitive_exam

The JSON files are seed input only: nothing reads them at runtime (CLAUDE.md section 3). Rows are checked with a
Pydantic contract; a bad row is rejected and listed on the run, and a run with rejects does not invalidate rows
missing from the source, so a broken file can never retire loaded data. Idempotent upsert by natural key; a row
an admin edited is a conflict, never overwritten (D4).
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, ValidationError, field_validator

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import Entity, PgStore, WriteCounts

REPO = Path(__file__).resolve().parents[3]
RULEBOOK_FILE = REPO / "data" / "iit_ug_rules.json"
RULEBOOK_ID = "ug"
OFFERINGS_DIR = REPO / "data" / "kb" / "offerings"
ACADEMIC_CALENDAR_FILE = REPO / "data" / "kb" / "calendar" / "academic_calendar.json"
EXAMS_FILE = REPO / "data" / "seed" / "competitive_exams" / "competitive_exams.json"

S, J = "scalar", "jsonb"
RULEBOOK = Entity("kb.rulebook", BaseModel, "rulebook_id", {"title": S})
RULE = Entity("kb.rule", BaseModel, "rulebook_id,rule_id", {
    "text": S, "formula": S, "hard": S, "weight": S, "per_instance": S, "enabled": S, "unformalized_reason": S,
    "source": S, "metadata": J})
VOCAB = Entity("kb.rule_vocabulary", BaseModel, "rulebook_id,key", {"value": J})
OFFERING = Entity("kb.offering", BaseModel, "term,code,section", {
    "term_alias": S, "parity": S, "title": S, "branch": S, "slot": S, "lecture": S, "tutorial": S, "practical": S,
    "design": S, "credits": S, "credits_raw": S, "course_types": J, "half": S, "mode_raw": S, "catalogue_code": S})
EVENT = Entity("kb.academic_event", BaseModel, "event_id", {
    "term": S, "term_alias": S, "kind": S, "activity": S, "audience": S, "start_date": S, "end_date": S, "raw": S,
    "quality_flags": J})
EXAM = Entity("kb.competitive_exam", BaseModel, "exam_id", {
    "name": S, "stage": S, "registration_open": S, "registration_close": S, "exam_date": S, "goal_tags": J,
    "prep_lead_days": S, "source_url": S})


# ---------------------------------------------------------------- row contracts
class RuleRow(BaseModel):
    id: str = Field(min_length=1)
    text: str = ""
    formula: Optional[str] = None
    hard: bool = True
    weight: int = 1
    per_instance: bool = False
    enabled: bool = True
    unformalized_reason: Optional[str] = None
    source: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class OfferingRow(BaseModel):
    term: str = Field(min_length=1)
    alias: str = Field(min_length=1)
    parity: Literal["ODD", "EVEN", "SUMMER"]
    code: str = Field(min_length=1)
    group: Optional[str] = None
    title: str = ""
    branch: Optional[str] = None
    slot: Optional[str] = None
    credits: dict[str, Any] = Field(default_factory=dict)
    course_types: list[str] = Field(default_factory=list)
    mode: str = ""
    catalogue_code: Optional[str] = None


class EventRow(BaseModel):
    term: str = Field(min_length=1)
    term_alias: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    activity: str = Field(min_length=1)
    audience: Optional[str] = None
    start: date
    end: Optional[date] = None
    raw: str = ""
    quality_flags: list[Any] = Field(default_factory=list)


class ExamRow(BaseModel):
    exam_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    stage: str = "EXAM"
    registration_open: Optional[date] = None
    registration_close: Optional[date] = None
    exam_date: Optional[datetime] = None
    goal_tags: list[str] = Field(default_factory=list)
    prep_lead_days: int = Field(default=30, ge=0)
    source_url: Optional[str] = None

    @field_validator("exam_date")
    @classmethod
    def _aware(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is not None and v.tzinfo is None:
            raise ValueError("exam_date needs a UTC offset")
        return v


def _rel(p: Path) -> str:
    return p.relative_to(REPO).as_posix() if p.is_relative_to(REPO) else str(p)


def half_of(mode: str) -> str:
    """The schedule's free-text mode ('FIRST-HALF', 'FIRSTHALF', 'SO,OE / REGULAR', ...) as full / first / second."""
    m = mode.upper().replace(" ", "")
    return "first" if "FIRST" in m else "second" if "SECOND" in m else "full"


def event_id(term_alias: str, kind: str, activity: str, audience: Optional[str]) -> str:
    """Stable across loads: a changed date re-versions the same row instead of making a new one."""
    key = f"{term_alias}|{kind}|{' '.join(activity.split())}|{audience or ''}"
    return "acad_" + hashlib.sha1(key.encode()).hexdigest()[:12]


def _write(store: PgStore, run: Run, plan: list[tuple[Entity, list[dict[str, Any]], str]], dry_run: bool,
           partition: str) -> dict[str, Any]:
    counts = WriteCounts()
    c = store.conn()
    with c.transaction(force_rollback=dry_run):
        for ent, rows, source_type in plan:
            store._upsert(c, ent, rows, counts, origin="seed", run_id=run.id, source_type=source_type,
                          full=not run.rejects)
    out = run.finish(counts)
    out["kb_rebuilt"] = {"partition": partition, "by_table": counts.by_table} if counts.changed and not dry_run \
        else None
    return out


# ---------------------------------------------------------------- partitions
def load_rulebook(store: PgStore, *, path: Path = RULEBOOK_FILE, dry_run: bool = False) -> dict[str, Any]:
    run = Run(store, "rulebook", _rel(path), file_hash([path]) if path.exists() else "", dry_run)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        run.rejects.append({"row": None, "key": None, "reason": f"cannot read rulebook: {e}"})
        return run.finish(WriteCounts(), failed=str(e))
    rules, seen = [], set()
    raw_rules = data.get("rules", [])
    run.rows_read = len(raw_rules) + len(data.get("vocabulary", {})) + 1
    for i, r in enumerate(raw_rules):
        try:
            m = RuleRow.model_validate(r)
        except ValidationError as e:
            run.rejects.append({"row": i, "key": r.get("id"), "reason": str(e.errors()[0]["msg"])})
            continue
        if m.id in seen:
            run.rejects.append({"row": i, "key": m.id, "reason": "duplicate rule id"})
            continue
        seen.add(m.id)
        known = set(RuleRow.model_fields)
        rules.append({"rulebook_id": RULEBOOK_ID, "rule_id": m.id, "text": m.text, "formula": m.formula,
                      "hard": m.hard, "weight": m.weight, "per_instance": m.per_instance, "enabled": m.enabled,
                      "unformalized_reason": m.unformalized_reason, "source": m.source, "metadata": m.metadata,
                      "extra": {k: v for k, v in r.items() if k not in known}, "ord": i})
    vocab = [{"rulebook_id": RULEBOOK_ID, "key": k, "value": v, "extra": {}, "ord": i}
             for i, (k, v) in enumerate((data.get("vocabulary") or {}).items())]
    book = [{"rulebook_id": RULEBOOK_ID, "title": str(data.get("source", "")),
             "extra": {k: v for k, v in data.items() if k not in ("source", "vocabulary", "rules")}, "ord": 0}]
    return _write(store, run, [(RULEBOOK, book, "institute"), (RULE, rules, "institute"),
                               (VOCAB, vocab, "institute")], dry_run, "rulebook")


def load_offerings(store: PgStore, *, root: Path = OFFERINGS_DIR, dry_run: bool = False) -> dict[str, Any]:
    files = sorted(root.glob("offerings_*.json")) if root.is_dir() else []
    run = Run(store, "offerings", _rel(root), file_hash(files) if files else "", dry_run)
    rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for f in files:
        try:
            items = json.loads(f.read_text(encoding="utf-8")).get("offerings", [])
        except (OSError, ValueError) as e:
            run.rejects.append({"row": None, "key": f.name, "reason": f"cannot read: {e}"})
            continue
        run.rows_read += len(items)
        for i, o in enumerate(items):
            try:
                m = OfferingRow.model_validate(o)
            except ValidationError as e:
                run.rejects.append({"row": i, "key": f"{f.name}:{o.get('code')}", "reason": str(e.errors()[0]["msg"])})
                continue
            section = (m.group or "").strip()
            k = (m.term, m.code, section)
            if k in rows:
                run.rejects.append({"row": i, "key": f"{m.term}:{m.code}:{section}", "reason": "duplicate offering"})
                continue
            cr = m.credits
            rows[k] = {"term": m.term, "code": m.code, "section": section, "term_alias": m.alias,
                       "parity": m.parity, "title": m.title, "branch": m.branch or "", "slot": m.slot or "",
                       "lecture": cr.get("L"), "tutorial": cr.get("T"), "practical": cr.get("P"),
                       "design": cr.get("D"), "credits": cr.get("C"), "credits_raw": str(cr.get("raw") or ""),
                       "course_types": m.course_types, "half": half_of(m.mode), "mode_raw": m.mode,
                       "catalogue_code": m.catalogue_code,
                       # meetings (days, times, rooms) are dropped on purpose (D35)
                       "extra": {k2: o[k2] for k2 in ("code_raw", "code_match", "source") if k2 in o},
                       "ord": len(rows)}
    return _write(store, run, [(OFFERING, list(rows.values()), "institute")], dry_run, "offerings")


def load_academic_calendar(store: PgStore, *, path: Path = ACADEMIC_CALENDAR_FILE,
                           dry_run: bool = False) -> dict[str, Any]:
    run = Run(store, "academic_calendar", _rel(path), file_hash([path]) if path.exists() else "", dry_run)
    try:
        items = json.loads(path.read_text(encoding="utf-8")).get("events", [])
    except (OSError, ValueError) as e:
        run.rejects.append({"row": None, "key": None, "reason": f"cannot read academic calendar: {e}"})
        return run.finish(WriteCounts(), failed=str(e))
    run.rows_read = len(items)
    rows: dict[str, dict[str, Any]] = {}
    for i, e in enumerate(items):
        try:
            m = EventRow.model_validate(e)
        except ValidationError as err:
            run.rejects.append({"row": i, "key": e.get("activity"), "reason": str(err.errors()[0]["msg"])})
            continue
        end = m.end or m.start
        if end < m.start:
            run.rejects.append({"row": i, "key": m.activity, "reason": "end before start"})
            continue
        eid = event_id(m.term_alias, m.kind, m.activity, m.audience)
        if eid in rows:
            run.rejects.append({"row": i, "key": m.activity, "reason": "duplicate event"})
            continue
        rows[eid] = {"event_id": eid, "term": m.term, "term_alias": m.term_alias, "kind": m.kind,
                     "activity": m.activity, "audience": m.audience, "start_date": m.start.isoformat(),
                     "end_date": end.isoformat(), "raw": m.raw, "quality_flags": m.quality_flags,
                     "extra": {"source": e["source"]} if "source" in e else {}, "ord": i}
    return _write(store, run, [(EVENT, list(rows.values()), "institute")], dry_run, "academic_calendar")


def load_competitive_exams(store: PgStore, *, path: Path = EXAMS_FILE, dry_run: bool = False) -> dict[str, Any]:
    run = Run(store, "competitive_exams", _rel(path), file_hash([path]) if path.exists() else "", dry_run)
    try:
        items = json.loads(path.read_text(encoding="utf-8")).get("exams", [])
    except (OSError, ValueError) as e:
        run.rejects.append({"row": None, "key": None, "reason": f"cannot read competitive exams: {e}"})
        return run.finish(WriteCounts(), failed=str(e))
    run.rows_read = len(items)
    rows: dict[str, dict[str, Any]] = {}
    for i, x in enumerate(items):
        try:
            m = ExamRow.model_validate(x)
        except ValidationError as err:
            run.rejects.append({"row": i, "key": x.get("exam_id"), "reason": str(err.errors()[0]["msg"])})
            continue
        if m.exam_id in rows:
            run.rejects.append({"row": i, "key": m.exam_id, "reason": "duplicate exam id"})
            continue
        known = set(ExamRow.model_fields)
        rows[m.exam_id] = {
            "exam_id": m.exam_id, "name": m.name, "stage": m.stage,
            "registration_open": m.registration_open.isoformat() if m.registration_open else None,
            "registration_close": m.registration_close.isoformat() if m.registration_close else None,
            "exam_date": m.exam_date.isoformat() if m.exam_date else None, "goal_tags": m.goal_tags,
            "prep_lead_days": m.prep_lead_days, "source_url": m.source_url,
            "extra": {k: v for k, v in x.items() if k not in known}, "ord": i}
    return _write(store, run, [(EXAM, list(rows.values()), "open_resource")], dry_run, "competitive_exams")


def load_all(store: PgStore, *, dry_run: bool = False) -> dict[str, Any]:
    return {"rulebook": load_rulebook(store, dry_run=dry_run),
            "offerings": load_offerings(store, dry_run=dry_run),
            "academic_calendar": load_academic_calendar(store, dry_run=dry_run),
            "competitive_exams": load_competitive_exams(store, dry_run=dry_run)}


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.ingest.reference")
    ap.add_argument("cmd", choices=["load"])
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    store = PgStore(database_url())
    try:
        out = load_all(store, dry_run=a.dry_run)
    finally:
        store.close()
    for name, r in out.items():
        print(f"{name}: +{r['inserted']} ~{r['updated']} ={r['unchanged']} -{r['invalidated']} "
              f"rejected {r['rejected']} ({r['status']})")
        for x in r["rejects"][:10]:
            print(f"  {x['key']}: {x['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
