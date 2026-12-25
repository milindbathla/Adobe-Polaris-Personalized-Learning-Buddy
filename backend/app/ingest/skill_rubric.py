"""The course -> skill rubric map (migration 0005).

    python -m backend.app.ingest.skill_rubric             # load data/seed/course_skill_rubric/sources.json
    python -m backend.app.ingest.skill_rubric --dry-run   # counts and warnings only, nothing written

One workbook screens every catalogue record against 204 canonical skills, each split into four components, and
cites the catalogue wording behind every component match. Its sheets become:

    Skill rubric      -> kb.rubric_skill, kb.rubric_component
    Course inventory  -> kb.course_rubric_record   (one row per catalogue record, including unmatched ones)
    Course to skill   -> kb.course_rubric_link     (explicit / conditional coverage, or an unverified title lead)
    Evidence          -> kb.course_rubric_evidence (one row per record, skill and component)

Weights are not ingested (D23): the source's "Coverage weight", "Contribution" and "Highest weight" columns are
skipped, and so are the per-sheet counts that only restate them. The Summary sheet is not stored.

The add-on records (ids "ADD-...") use their own statuses: provisional (a variant or proposal), comparison (a
similar course elsewhere) and activity rules, kept apart from explicit syllabus coverage (D27). A course code the
catalogue does not have gets a stub row in ``kb.catalogue_course`` (code and title, the rest blank,
``source_type`` 'open_resource', ``extra.stub``); the catalogue loader keeps those stubs and replaces one when the
catalogue gains the code. Slash-listed codes get no stub and are reported as ``pending_reference``.

Unknown status values reject that row (recorded on the ingest run) and turn off invalidation for the run. One ingest run, idempotent; a row missing from a new source gets
``invalid_at``.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import Entity, PgStore, WriteCounts

from .courses import COURSE
from .xlsx import read_workbook

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "data" / "seed" / "course_skill_rubric" / "sources.json"
S, J = "scalar", "jsonb"


def _ent(table: str, key: str, **cols: str) -> Entity:
    return Entity(table, BaseModel, key, dict(cols))


SKILL = _ent("kb.rubric_skill", "id", name=S, domain=S, cues=J)
COMPONENT = _ent("kb.rubric_component", "id", skill_id=S, component_no=S, name=S)
RECORD = _ent("kb.course_rubric_record", "record_id", course_code=S, title=S, source_sheet=S, mapping_status=S,
              description_status=S, repeated_code=S, credits_as_listed=S, prereq_as_listed=S, catalogue_cell=S)
LINK = _ent("kb.course_rubric_link", "record_id,skill_id", course_code=S, status=S, explicit_components=J,
            optional_components=J, evidence_preview=S)
EVIDENCE = _ent("kb.course_rubric_evidence", "id", record_id=S, course_code=S, skill_id=S, component_no=S,
                classification=S, matched_wording=S, excerpt=S, catalogue_cell=S)
ENTITIES = {e.table: e for e in (SKILL, COMPONENT, RECORD, LINK, EVIDENCE, COURSE)}

# source wording -> stored value; anything else is rejected so a changed source cannot slip through silently.
# The add-on records (record ids "ADD-...", D27) bring the second half of each map. Source wording that names an
# institute is stored as a neutral code ("own" = the catalogue's institute, "peer" = another institute).
RECORD_STATUS = {"Scored skills": "scored", "Title leads only": "title_leads_only",
                 "No confident rubric match": "no_match", "Insufficient description": "insufficient_description",
                 "Provisional scored skills": "provisional_scored", "Comparison source only": "comparison_only",
                 "Activity rules only": "activity_rules_only"}
DESCRIPTION = {"Description available": "available", "Limited description": "limited",
               "Partial description": "partial", "Missing or placeholder": "missing",
               "IIT course": "own_course", "IIT course variant or proposal": "own_variant_or_proposal",
               "IIT comparison": "own_comparison", "Other IIT comparison": "peer_institute_comparison",
               "International comparison": "international_comparison", "IIT activity rules": "activity_rules"}
LINK_STATUS = {"Explicit syllabus coverage": "explicit", "Includes conditional syllabus coverage": "conditional",
               "Title lead; coverage unverified": "title_lead", "Provisional variant coverage": "provisional",
               "Provisional optional route": "provisional_optional",
               "Comparison title lead; unweighted": "comparison_title_lead"}
NO_LINK = {"No confident rubric match", "Insufficient description",        # record-level statuses, no skill
           "Comparison source only", "Activity rules only"}
CLASSIFICATION = {"Explicit syllabus": "explicit", "Conditional syllabus": "conditional",
                  "IIT variant or proposal": "provisional", "Optional topic route": "optional_route"}
UNVERIFIED = {"title_lead", "comparison_title_lead"}   # a skill guessed from the title, no component evidence
STUB_SOURCE_TYPE = "open_resource"   # catalogue stubs this loader owns; the PDF catalogue's rows are 'institute'
_CODE = re.compile(r"[A-Z]{2,5}\d{3}[A-Z]{0,2}\d?")


def clean_code(raw: str) -> str:
    """'EE490.' -> 'EE490' (a stray full stop in the source). Slash-listed codes stay as printed."""
    return raw.strip().rstrip(".").strip()


def _names(cell: str) -> list[str]:
    return [x.strip() for x in (cell or "").split(";") if x.strip()]


def _cues(cell: str) -> list[str]:
    return [x.strip() for x in (cell or "").split(",") if x.strip()]


def build(path: Path, known_codes: set[str]) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]],
                                                      list[str], dict[str, Any]]:
    """Rows per table, rejected rows, warnings, summary."""
    wb = read_workbook(path, only=lambda n: n in {"Skill rubric", "Course inventory", "Course to skill", "Evidence"})
    rejects: list[dict[str, Any]] = []

    def reject(sheet: str, r: dict[str, str], why: str) -> None:
        rejects.append({"row": int(r["_row"]), "key": sheet, "reason": why})

    skills, comps = [], []
    for i, r in enumerate(wb["Skill rubric"].table("Canonical skill")):
        sid = r["Skill ID"].strip()
        skills.append({"id": sid, "name": r["Canonical skill"].strip(), "domain": r.get("Domain", "").strip(),
                       "cues": _cues(r.get("Alternate terms and subject cues", "")), "extra": {}, "ord": i})
        for n in range(1, 5):
            if name := r.get(f"Component {n}", "").strip():
                comps.append({"id": f"{sid}.{n}", "skill_id": sid, "component_no": n, "name": name, "extra": {},
                              "ord": len(comps)})
    skill_ids = {s["id"] for s in skills}

    records = []
    for r in wb["Course inventory"].table("Course code"):
        st, ds = RECORD_STATUS.get(r.get("Mapping status", "")), DESCRIPTION.get(r.get("Description status", ""))
        if st is None or ds is None:
            reject("Course inventory", r, f"unknown status {r.get('Mapping status')!r} / {r.get('Description status')!r}")
            continue
        raw = r["Course code"].strip()
        records.append({"record_id": r["Course record ID"].strip(), "course_code": clean_code(raw),
                        "title": r.get("Course title", "").strip(), "source_sheet": r.get("Source sheet", "").strip(),
                        "mapping_status": st, "description_status": ds,
                        "repeated_code": bool(r.get("Code review", "").strip()),
                        "credits_as_listed": r.get("Credits as listed", "").strip(),
                        "prereq_as_listed": r.get("Prerequisite as listed", "").strip(),
                        "catalogue_cell": r.get("Catalogue cell", "").strip(),
                        "extra": {"code_as_printed": raw} if clean_code(raw) != raw else {}, "ord": len(records)})
    record_ids = {r["record_id"] for r in records}

    links = []
    for r in wb["Course to skill"].table("Course code"):
        raw = r.get("Mapping status", "")
        if raw in NO_LINK and not r.get("Skill ID"):
            continue                      # carried by the record's mapping_status
        st, sid, rec = LINK_STATUS.get(raw), r.get("Skill ID", "").strip(), r["Course record ID"].strip()
        if st is None or sid not in skill_ids or rec not in record_ids:
            reject("Course to skill", r, f"unknown status {raw!r}, skill {sid!r} or record {rec!r}")
            continue
        links.append({"record_id": rec, "skill_id": sid, "course_code": clean_code(r["Course code"]), "status": st,
                      "explicit_components": _names(r.get("Explicit component names", "")),
                      "optional_components": _names(r.get("Optional component names", "")),
                      "evidence_preview": r.get("Evidence preview", "").strip(), "extra": {}, "ord": len(links)})
    link_keys = {(l["record_id"], l["skill_id"]) for l in links}

    evidence = []
    for r in wb["Evidence"].table("Course code"):
        cls, sid, rec = CLASSIFICATION.get(r.get("Evidence classification", "")), r["Skill ID"].strip(), \
            r["Course record ID"].strip()
        try:
            n = int(r.get("Component number", ""))
        except ValueError:
            n = 0
        if cls is None or not 1 <= n <= 4 or (rec, sid) not in link_keys:
            reject("Evidence", r, f"unknown classification, component or link ({rec}, {sid}, {n})")
            continue
        evidence.append({"id": f"{rec}|{sid}.{n}", "record_id": rec, "course_code": clean_code(r["Course code"]),
                         "skill_id": sid, "component_no": n, "classification": cls,
                         "matched_wording": r.get("Matched wording", "").strip(),
                         "excerpt": r.get("Catalogue excerpt", "").strip(),
                         "catalogue_cell": r.get("Catalogue cell", "").strip(), "extra": {}, "ord": len(evidence)})

    # codes the catalogue lacks become stub catalogue rows (code and title only, the rest left blank); a
    # slash-listed code ("ME496/ME497") is not one course, so it stays a pending_reference instead
    by_code: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        by_code.setdefault(r["course_code"], []).append(r)
    missing = sorted(set(by_code) - known_codes)
    stub_codes = [c for c in missing if _CODE.fullmatch(c)]
    pending = [c for c in missing if not _CODE.fullmatch(c)]
    warnings = [f"pending_reference: {c} is not one catalogue code (slash-listed); no stub added" for c in pending]
    stubs = [{"code": c, "catalogue_year": "", "years": [], "in_current_catalogue": False, "dept": "",
              "title": by_code[c][0]["title"] or c, "credits": {}, "credits_total": None, "content": "",
              "topics": [], "textbooks": "", "prerequisites": None, "cross_listed": [], "also_listed_in": [],
              "source_file": "", "source_page": None,
              "extra": {"stub": True, "added_by": "course_skill_rubric",
                        "record_ids": [r["record_id"] for r in by_code[c]]}, "ord": i}
             for i, c in enumerate(stub_codes)]
    by_status = {s: sum(l["status"] == s for l in links) for s in LINK_STATUS.values()}
    verified = {l["course_code"] for l in links if l["status"] not in UNVERIFIED}
    summary = {
        "skills": len(skills), "components": len(comps), "records": len(records),
        "addon_records": sum(r["record_id"].startswith("ADD-") for r in records), "links": len(links),
        "links_by_status": by_status, "evidence": len(evidence), "catalogue_courses": len(known_codes),
        "catalogue_courses_with_component_evidence": len(verified & known_codes),
        "catalogue_courses_not_in_source": len(known_codes - set(by_code)),
        "catalogue_stubs": len(stubs), "pending_courses": len(pending),
    }
    rows = {SKILL.table: skills, COMPONENT.table: comps, RECORD.table: records, LINK.table: links,
            EVIDENCE.table: evidence, COURSE.table: stubs}
    return rows, rejects, warnings, summary


def catalogue_codes(repo: Path = REPO) -> set[str]:
    from .courses import CONFIG as COURSE_CONFIG
    cfg = json.loads(COURSE_CONFIG.read_text(encoding="utf-8"))
    codes: set[str] = set()
    for p in cfg["catalogue"]:
        if (repo / p).exists():
            codes |= {c["code"] for c in json.loads((repo / p).read_text(encoding="utf-8"))["courses"]}
    return codes


def load_all(store: PgStore, *, config: Path = CONFIG, repo: Path = REPO, dry_run: bool = False) -> dict[str, Any]:
    cfg = json.loads(config.read_text(encoding="utf-8"))
    path = repo / cfg["file"]
    out: dict[str, Any] = {"missing": [], "summary": {}}
    if not path.exists():
        out["missing"].append(cfg["file"])
        out["rubric"] = None
        return out
    run = Run(store, cfg["source_key"], cfg["file"], file_hash([path]), dry_run, origin="ingest")
    try:
        # a code that already has a catalogue row of its own (live or retired) never gets a stub: the stub
        # upsert is scoped to stubs and must not collide with that row's key
        own = {r["code"] for r in store.conn().execute(
            "SELECT code FROM kb.catalogue_course WHERE source_type <> %s", (STUB_SOURCE_TYPE,))}
        rows, rejects, warnings, summary = build(path, catalogue_codes(repo) | own)
    except Exception as e:  # noqa: BLE001  an unreadable file fails the run, recorded, not a crash
        run.rejects.append({"row": None, "key": cfg["source_key"], "reason": f"cannot read workbook: {e}"})
        out["rubric"] = run.finish(WriteCounts(), failed=str(e))
        return out
    run.rows_read = sum(len(v) for v in rows.values()) + len(rejects)
    run.rejects += rejects + [{"row": None, "key": cfg["source_key"], "reason": w} for w in warnings]
    counts = WriteCounts()
    c = store.conn()
    with c.transaction(force_rollback=dry_run):
        for table, rs in rows.items():
            # a rejected row must not invalidate the version already loaded; catalogue stubs are scoped to the
            # rows this loader owns so the PDF catalogue's own rows are never touched
            store._upsert(c, ENTITIES[table], rs, counts, origin="ingest", run_id=run.id,
                          source_type=STUB_SOURCE_TYPE, full=not rejects,
                          where=("source_type", STUB_SOURCE_TYPE) if table == COURSE.table else None)
    out["rubric"] = run.finish(counts)
    out["summary"] = summary
    return out


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url
    from backend.app.db.migrate import migrate

    ap = argparse.ArgumentParser(prog="backend.app.ingest.skill_rubric")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--warnings", type=int, default=5, help="warnings to print")
    a = ap.parse_args(argv)
    url = database_url()
    migrate(url)
    store = PgStore(url)
    try:
        out = load_all(store, dry_run=a.dry_run)
    finally:
        store.close()
    for p in out["missing"]:
        print(f"missing source (skipped): {p}")
    r = out["rubric"]
    if r:
        print(f"rubric run {r['run_id']} {r['status']}{' (dry run)' if a.dry_run else ''} read {r['rows_read']}"
              f"  +{r['inserted']} ~{r['updated']} ={r['unchanged']} -{r['invalidated']} conflicts {r['conflicts']} "
              f"warnings {r['rejected']}")
        for x in r["rejects"][:a.warnings]:
            print(f"     {x['reason']}")
    print(json.dumps(out["summary"], indent=2))
    return 1 if r and r["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
