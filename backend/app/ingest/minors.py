"""Compiled Minors workbook -> kb.minor / kb.minor_group / kb.minor_course (migration 0018, decision D42).

    python -m backend.app.ingest.minors load [--dry-run] [-v]          (make minors[-dry])

Source: the workbook named in data/seed/minors/sources.json, read from a local file only. One sheet, one row per
Minor, headers in row 1 (``Minor title``, ``Course requirements``, ``Credit requirement`` ...). One ingest_run per
load.

Only active Minors load (D42): a Minor whose remarks say it "has been discontinued", or that the config's ``skip``
list names (batch-restricted ones), is skipped and listed on the run with its reason, never rejected. Titles are
stored cleaned only: trailing footnote markers dropped, the config's ``title_fixes`` applied, title case.

The ``Course requirements`` cell is free text, parsed line by line:

* a line with no course code that announces a block starts a group: "Compulsory Course(s):" -> compulsory,
  "Any THREE from:" / "And, ONE from:" / "TWO courses from following" -> choose_n, "27 credits worth of ..." ->
  choose_credits, "At most one of ..." -> cap, a bare "courses:" -> decided as below;
* any other line is one slot; "A / B" and "A or B" (outside parentheses) are alternatives for that slot. The first
  course code of each alternative is the course, a following "[09]" or "(9)" its credits, the rest its note
  ("[odd semester]", "(Prerequisite TA202A)", "**"). An alternative with no course code ("DE PG-1", "MEXXXA") is a
  placeholder;
* lines before any block header form one group whose kind comes from the credit requirement: compulsory when the
  slots' listed credits fit inside it (or, with no credits listed, when there are at most four slots), else
  choose_credits for the required credits. A Minor whose structure cannot be settled this way loads with
  ``parse_status = needs_review``; the raw cells stay in ``extra``.

Course codes are checked against kb.catalogue_course: a code the catalogue has is kept; an old-template code whose
"A" suffix the catalogue lacks maps to the code without it (``CS345A`` -> ``CS345``; the printed code stays in
``code_as_printed``); anything else loads as ``pending_reference``, a warning (CLAUDE.md 9.1). Idempotent upsert by
key; a Minor missing from a new version of the file is invalidated, never deleted; an admin edit is never
overwritten (it counts as a conflict).
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Literal, Optional

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.app.ingest.xlsx import Sheet, read_workbook
from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import Entity, PgStore, WriteCounts

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "data" / "seed" / "minors" / "sources.json"
PARTITION = "minors"

HEADERS = {"source entry": "entry", "department(s)": "dept", "minor title": "title",
           "applicability as printed": "applicability", "prerequisites": "prereq",
           "course requirements": "courses", "credit requirement": "credits", "remarks": "remarks",
           "template as printed": "template", "pdf page": "page", "source revision": "revision"}
REQUIRED = ("dept", "title", "courses")
_CODE = re.compile(r"\b([A-Z]{2,4})\s?(\d{3}[A-Z]{0,2}\d?)\b")
_CREDIT = re.compile(r"^\s*[\[(]\s*(\d{1,2})\b\s*[\])]?")
_NUM_WORDS = {w: i for i, w in enumerate(
    ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"])}
_COUNT = r"(\d+|" + "|".join(_NUM_WORDS) + r")"
_SMALL = {"and", "of", "in", "the", "for", "or", "&"}


# ====================================================================== contracts (the migration's checks)
class Minor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    minor_id: str = Field(pattern=r"^[a-z0-9_]+$")
    title: str = Field(min_length=1)
    dept_codes: list[str]
    applicability: str = ""
    batch_from: Optional[int] = Field(default=None, ge=2000, le=2100)
    batch_to: Optional[int] = Field(default=None, ge=2000, le=2100)
    prerequisite_text: str = ""
    credits_min: Optional[int] = Field(default=None, gt=0)
    credits_max: Optional[int] = Field(default=None, gt=0)
    remarks: str = ""
    parse_status: Literal["ok", "needs_review"]
    template_no: str = ""
    source_page: Optional[int] = Field(default=None, gt=0)
    source_revision: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)
    ord: int = 0

    def model_post_init(self, _: Any) -> None:
        if self.credits_min and self.credits_max and self.credits_max < self.credits_min:
            raise ValueError("credits_max below credits_min")


class MinorGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    minor_id: str
    group_no: int = Field(gt=0)
    kind: Literal["compulsory", "choose_n", "choose_credits", "cap"]
    n_required: Optional[int] = Field(default=None, gt=0)
    credits_required: Optional[int] = Field(default=None, gt=0)
    n_max: Optional[int] = Field(default=None, gt=0)
    label_as_printed: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)
    ord: int = 0

    def model_post_init(self, _: Any) -> None:
        need = {"choose_n": self.n_required, "choose_credits": self.credits_required, "cap": self.n_max}
        if self.kind in need and need[self.kind] is None:
            raise ValueError(f"{self.kind} group without its number")


class MinorCourse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    minor_id: str
    group_no: int = Field(gt=0)
    slot_no: int = Field(gt=0)
    option_no: int = Field(gt=0)
    course_code: str = ""
    code_as_printed: str = ""
    credits_as_listed: Optional[int] = Field(default=None, gt=0)
    note: str = ""
    reference_status: Literal["resolved", "pending_reference", "placeholder"]
    extra: dict[str, Any] = Field(default_factory=dict)
    ord: int = 0

    def model_post_init(self, _: Any) -> None:
        if (self.reference_status == "placeholder") != (self.course_code == ""):
            raise ValueError("a placeholder has no course_code, and only a placeholder")


def _entity(table: str, model: type[BaseModel], key: str, jsonb: set[str] = frozenset()) -> Entity:
    keys = key.split(",")
    return Entity(table, model, key, {f: ("jsonb" if f in jsonb else "scalar") for f in model.model_fields
                                       if f not in keys and f not in ("extra", "ord")})


MINOR = _entity("kb.minor", Minor, "minor_id", {"dept_codes"})
GROUP = _entity("kb.minor_group", MinorGroup, "minor_id,group_no")
COURSE = _entity("kb.minor_course", MinorCourse, "minor_id,group_no,slot_no,option_no")
ENTITIES = (MINOR, GROUP, COURSE)   # load order: groups and courses reference kb.minor


# ====================================================================== pure helpers
def clean_title(raw: str, cfg: dict[str, Any]) -> str:
    t = re.sub(r"\s*(\*+\d*|%)\s*$", "", raw.strip())
    t = re.sub(r"\s*/\s*", " / ", re.sub(r"\s+", " ", t))
    for wrong, right in cfg.get("title_fixes", {}).items():
        t = re.sub(re.escape(wrong), right, t, flags=re.I)
    acronyms = {a.upper() for a in cfg.get("acronyms", [])}

    def word(w: str, first: bool) -> str:
        if w.upper() in acronyms:
            return w.upper()
        if not first and w.lower() in _SMALL:
            return w.lower()
        return "-".join(p[:1].upper() + p[1:].lower() for p in w.split("-"))

    return " ".join(word(w, i == 0) for i, w in enumerate(t.split(" ")))


def dept_codes(raw: str, cfg: dict[str, Any]) -> Optional[list[str]]:
    low = re.sub(r"\s+", " ", raw.strip().lower())
    for name, code in cfg["dept_codes"].items():
        if low.startswith(name):
            return list(code) if isinstance(code, list) else [code]
    return None


def credits(raw: str) -> tuple[Optional[int], Optional[int]]:
    """'32-34', '31/33', 'Minimum 38-44 credits', '1) For each Minor stream, the minimum ... is 30.'"""
    text = re.sub(r"^\s*\d+\)\s*", "", raw or "")
    nums = [int(n) for n in re.findall(r"\d+", text) if 4 <= int(n) <= 80]
    return (min(nums), max(nums)) if nums else (None, None)


def batches(raw: str) -> tuple[Optional[int], Optional[int]]:
    """'New UGARC (Y22 and later)' -> (2022, None); 'Till Y25 Batch' -> (None, 2025)."""
    m = re.search(r"\bY(\d{2})\b", raw or "")
    if not m:
        return None, None
    year = 2000 + int(m.group(1))
    return (None, year) if re.search(r"\btill\b|\bup ?to\b", raw, re.I) else (year, None)


def header(line: str) -> Optional[dict[str, Any]]:
    """The group a block-header line starts, or None for a course line."""
    low = line.lower().strip().rstrip("*").strip()
    if _CODE.search(line):
        return None
    if "compulsory" in low:
        return {"kind": "compulsory"}
    m = re.search(r"\bat most " + _COUNT + r"\b", low)
    if m:
        return {"kind": "cap", "n_max": _count(m.group(1))}
    m = re.search(r"\b(\d+) credits worth\b", low)
    if m:
        return {"kind": "choose_credits", "credits_required": int(m.group(1))}
    m = re.search(r"\b" + _COUNT + r"\b\s+(courses?\b|from\b|department\b)", low)
    if m:
        return {"kind": "choose_n", "n_required": _count(m.group(1))}
    if low.rstrip(":") in ("courses", "course"):
        return {"kind": None}
    return None


def _count(word: str) -> int:
    return int(word) if word.isdigit() else _NUM_WORDS[word]


def split_options(line: str) -> list[str]:
    """'A [9]/ B [9]' and 'A (11) or B (11)' -> alternatives; separators inside parentheses do not split."""
    parts, depth, cur, i = [], 0, "", 0
    while i < len(line):
        ch = line[i]
        depth += ch == "("
        depth -= ch == ")" and depth > 0
        if depth == 0 and ch == "/":
            parts.append(cur)
            cur, i = "", i + 1
            continue
        if depth == 0 and line[i:i + 4].lower() == " or ":
            parts.append(cur)
            cur, i = "", i + 4
            continue
        cur += ch
        i += 1
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


def resolve(printed: str, known: set[str]) -> tuple[str, str]:
    """(course_code, reference_status) for a printed code."""
    code = printed.replace(" ", "")
    if code in known:
        return code, "resolved"
    if code.endswith("A") and code[:-1] in known:
        return code[:-1], "resolved"
    return code, "pending_reference"


def option(part: str, known: set[str]) -> dict[str, Any]:
    m = _CODE.search(part)
    if not m:
        c = re.search(r"[\[(]\s*(\d{1,2})\b", part)
        return {"course_code": "", "code_as_printed": "", "credits_as_listed": int(c.group(1)) if c else None,
                "note": part.strip(), "reference_status": "placeholder"}
    printed = part[m.start():m.end()]
    rest = part[m.end():]
    c = _CREDIT.match(rest)
    cr = int(c.group(1)) if c else None
    note = (part[:m.start()] + (rest[c.end():] if c else rest)).strip(" -,:")
    code, status = resolve(printed, known)
    return {"course_code": code, "code_as_printed": printed, "credits_as_listed": cr or None, "note": note,
            "reference_status": status}


def parse_requirements(text: str, credits_min: Optional[int], credits_max: Optional[int],
                       known: set[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Groups ({kind, numbers, label, slots: [[option, ...], ...]}) and the reasons the parse needs review."""
    groups: list[dict[str, Any]] = []
    review: list[str] = []
    cur: Optional[dict[str, Any]] = None
    for raw in (text or "").split("\n"):
        line = raw.strip()
        if not line or line == "-":
            continue
        h = header(line)
        if h is not None:
            cur = {**h, "label": line, "slots": []}
            groups.append(cur)
            continue
        if cur is None:
            cur = {"kind": None, "label": "", "slots": []}
            groups.append(cur)
        cur["slots"].append([{**option(p, known), "line": line} for p in split_options(line)])
    for g in groups:
        if not g["slots"]:
            review.append(f"block '{g['label']}' lists no course")
        if g["kind"] is None:
            listed = sum((s[0]["credits_as_listed"] or 0) for s in g["slots"])
            ceiling = credits_max or credits_min
            if listed and ceiling:
                g.update({"kind": "compulsory"} if listed <= ceiling else
                         {"kind": "choose_credits", "credits_required": credits_min})
            elif not listed and len(g["slots"]) <= 4:
                g["kind"] = "compulsory"
            elif credits_min:
                g.update({"kind": "choose_credits", "credits_required": credits_min})
            else:
                g["kind"] = "compulsory"
                review.append("no block header and no credit requirement: read as all compulsory")
        if g["kind"] == "choose_n" and g.get("n_required", 0) > len(g["slots"]):
            review.append(f"'{g['label']}' asks for {g['n_required']} of {len(g['slots'])} listed")
    if not groups:
        review.append("no course requirement")
    return groups, review


def columns_of(sheet: Sheet) -> dict[str, str]:
    first = sheet.rows.get(min(sheet.rows), {}) if sheet.rows else {}
    return {HEADERS[v.strip().lower()]: col for col, v in first.items() if v and v.strip().lower() in HEADERS}


def build(rel: str, sheet: Sheet, cfg: dict[str, Any], known: set[str]) -> dict[str, Any]:
    """Rows per table, rejects, warnings, skipped Minors and a summary. Pure: no database."""
    cols = columns_of(sheet)
    out: dict[str, Any] = {"rows": {e.table: [] for e in ENTITIES}, "rejects": [], "warnings": [], "skipped": [],
                           "summary": {}}
    missing = [h for h in REQUIRED if h not in cols]
    if missing:
        out["rejects"].append({"row": 1, "key": sheet.name, "reason": f"missing headers: {missing}"})
        return out
    skip = {(s["dept"], s["title"].lower()): s["reason"] for s in cfg.get("skip", [])}
    parsed: list[dict[str, Any]] = []
    for rn in sorted(sheet.rows)[1:]:
        cell = {k: (sheet.rows[rn].get(col) or "").strip() for k, col in cols.items()}
        if not cell["title"] and not cell["courses"]:
            continue
        depts = dept_codes(cell["dept"], cfg)
        if not depts:
            out["rejects"].append({"row": rn, "key": cell["dept"], "reason": "unknown department: add it to "
                                   "dept_codes in sources.json"})
            continue
        title = clean_title(cell["title"], cfg)
        reason = ("discontinued (remark)" if re.search(r"\bbeen discontinued\b", cell.get("remarks", ""), re.I)
                  else skip.get((depts[0], title.lower())))
        if reason:
            out["skipped"].append({"row": rn, "minor": f"{'/'.join(depts)} {title}", "reason": reason})
            continue
        parsed.append({"row": rn, "cell": cell, "depts": depts, "title": title})

    base = {p["row"]: "_".join(d.lower() for d in p["depts"]) + "_" + re.sub(r"[^a-z0-9]+", "_",
                                                                             p["title"].lower()).strip("_")
            for p in parsed}
    taken: dict[str, int] = {}
    for v in base.values():
        taken[v] = taken.get(v, 0) + 1
    pending: dict[str, set[str]] = {}
    for i, p in enumerate(parsed):
        cell, rn = p["cell"], p["row"]
        lo, hi = credits(cell.get("credits", ""))
        b_from, b_to = batches(cell.get("applicability", ""))
        mid = base[rn]
        if taken[mid] > 1:   # two versions of one Minor (by batch): the batch names each
            mid += f"_to_y{b_to % 100}" if b_to else f"_from_y{b_from % 100}" if b_from else f"_row{rn}"
        groups, review = parse_requirements(cell["courses"], lo, hi, known)
        page = cell.get("page", "")
        try:
            minor = Minor(minor_id=mid, title=p["title"], dept_codes=p["depts"],
                          applicability=cell.get("applicability", ""), batch_from=b_from, batch_to=b_to,
                          prerequisite_text=cell.get("prereq", ""), credits_min=lo, credits_max=hi,
                          remarks=cell.get("remarks", ""), parse_status="needs_review" if review else "ok",
                          template_no=cell.get("template", ""),
                          source_page=int(float(page)) if re.fullmatch(r"\d+(\.0+)?", page) else None,
                          source_revision=cell.get("revision", ""), ord=i,
                          extra={"source_row": rn, "source_entry": cell.get("entry", ""), "cells": cell,
                                 **({"review": review} if review else {})})
            grows, crows = [], []
            for gno, g in enumerate(groups, 1):
                grows.append(MinorGroup(minor_id=mid, group_no=gno, kind=g["kind"], n_required=g.get("n_required"),
                                        credits_required=g.get("credits_required"), n_max=g.get("n_max"),
                                        label_as_printed=g["label"], ord=gno))
                for sno, slot in enumerate(g["slots"], 1):
                    for ono, o in enumerate(slot, 1):
                        crows.append(MinorCourse(minor_id=mid, group_no=gno, slot_no=sno, option_no=ono,
                                                 course_code=o["course_code"], code_as_printed=o["code_as_printed"],
                                                 credits_as_listed=o["credits_as_listed"], note=o["note"],
                                                 reference_status=o["reference_status"],
                                                 extra={"line_as_printed": o["line"]}, ord=len(crows)))
                        if o["reference_status"] == "pending_reference":
                            pending.setdefault(o["course_code"], set()).add(mid)
        except ValidationError as e:
            out["rejects"].append({"row": rn, "key": mid, "reason": f"invalid: {e.errors()[0]['msg']}"})
            continue
        out["rows"][MINOR.table].append(minor.model_dump())
        out["rows"][GROUP.table] += [g.model_dump() for g in grows]
        out["rows"][COURSE.table] += [c.model_dump() for c in crows]
        if review:
            out["warnings"].append(f"{mid}: needs_review: {'; '.join(review)}")
    for code, mids in sorted(pending.items()):
        out["warnings"].append(f"pending_reference: course {code} is not in the catalogue ({', '.join(sorted(mids))})")
    courses = out["rows"][COURSE.table]
    out["summary"] = {"minors": len(out["rows"][MINOR.table]), "groups": len(out["rows"][GROUP.table]),
                      "course_options": len(courses), "skipped": len(out["skipped"]),
                      "resolved": sum(c["reference_status"] == "resolved" for c in courses),
                      "suffix_dropped": sum(c["reference_status"] == "resolved"
                                            and c["course_code"] != c["code_as_printed"].replace(" ", "")
                                            for c in courses),
                      "pending_reference": sum(c["reference_status"] == "pending_reference" for c in courses),
                      "placeholders": sum(c["reference_status"] == "placeholder" for c in courses),
                      "needs_review": sum(m["parse_status"] == "needs_review" for m in out["rows"][MINOR.table])}
    return out


def catalogue_codes(store: PgStore) -> set[str]:
    return {r["code"] for r in store.conn().execute(
        "SELECT code FROM kb.catalogue_course WHERE invalid_at IS NULL")}


# ====================================================================== load
def load(store: PgStore, *, config: Path = CONFIG, repo: Path = REPO, dry_run: bool = False) -> dict[str, Any]:
    """Returns {missing, run, summary, skipped, warnings, kb_rebuilt}."""
    cfg = json.loads(config.read_text(encoding="utf-8"))
    path = repo / cfg["file"]
    rel = path.relative_to(repo).as_posix() if path.is_relative_to(repo) else str(path)
    out: dict[str, Any] = {"missing": [], "run": None, "summary": {}, "skipped": [], "warnings": [],
                           "kb_rebuilt": None}
    if not path.exists():
        out["missing"].append(rel)  # reported, not raised
        return out
    run = Run(store, cfg["source_key"], rel, file_hash([path, config]), dry_run, origin="ingest")
    try:
        sheets = read_workbook(path)
    except Exception as e:  # noqa: BLE001  an unreadable file fails its run, recorded, not a crash
        run.rejects.append({"row": None, "key": cfg["file"], "reason": f"cannot read source: {e}"})
        out["run"] = run.finish(WriteCounts(), failed=str(e))
        return out
    sheet = next(iter(sheets.values()))
    built = build(rel, sheet, cfg, catalogue_codes(store))
    run.rows_read = max(len(sheet.rows) - 1, 0)
    run.rejects += built["rejects"]
    counts = WriteCounts()
    c = store.conn()
    with c.transaction(force_rollback=dry_run):
        for ent in ENTITIES:
            # a rejected Minor must not invalidate the version an earlier run loaded
            store._upsert(c, ent, built["rows"][ent.table], counts, origin="ingest", run_id=run.id,
                          source_type=cfg["source_type"], full=not built["rejects"])
    out["run"] = run.finish(counts)
    store.conn().execute("UPDATE ingest.ingest_run SET detail = detail || %s WHERE id = %s",
                         (Jsonb({"skipped": built["skipped"], "warnings": built["warnings"],
                                 "summary": built["summary"]}), run.id))
    out.update(summary=built["summary"], skipped=built["skipped"], warnings=built["warnings"])
    if counts.changed and not dry_run:  # one change event per run, never one per row (CLAUDE.md 9.2)
        out["kb_rebuilt"] = {"partition": PARTITION, "by_table": counts.by_table}
    return out


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.ingest.minors")
    ap.add_argument("cmd", choices=["load"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true", help="print every warning")
    a = ap.parse_args(argv)
    store = PgStore(database_url())
    try:
        out = load(store, dry_run=a.dry_run)
    finally:
        store.close()
    for p in out["missing"]:
        print(f"source missing (skipped): {p}")
    r = out["run"]
    if r:
        s = out["summary"]
        print(f"minors: +{r['inserted']} ~{r['updated']} ={r['unchanged']} -{r['invalidated']} "
              f"conflicts {r['conflicts']} rejected {r['rejected']} ({r['status']}{', dry run' if a.dry_run else ''})")
        print(f"  {s.get('minors', 0)} minors, {s.get('groups', 0)} groups, {s.get('course_options', 0)} course "
              f"options: {s.get('resolved', 0)} resolved ({s.get('suffix_dropped', 0)} after dropping 'A'), "
              f"{s.get('pending_reference', 0)} pending, {s.get('placeholders', 0)} placeholders; "
              f"{s.get('needs_review', 0)} need review")
        for x in r["rejects"]:
            print(f"  reject row {x['row']} {x['key']}: {x['reason']}")
        for x in out["skipped"]:
            print(f"  skipped row {x['row']} {x['minor']}: {x['reason']}")
        warnings = out["warnings"] if a.verbose else [w for w in out["warnings"] if "needs_review" in w]
        for w in warnings:
            print(f"  warning {w}")
        if not a.verbose and len(warnings) < len(out["warnings"]):
            print(f"  ({len(out['warnings']) - len(warnings)} pending-reference warnings; -v lists them)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
