"""Course catalogue and the central course -> skill map (migration 0004).

    python -m backend.app.ingest.courses                # load everything listed in data/seed/course_workbooks/sources.json
    python -m backend.app.ingest.courses --dry-run      # counts and warnings only, nothing written

Two ingest runs:

* ``catalogue``: both catalogue years into ``kb.catalogue_course``. A code listed in more than one year keeps the
  latest year's row (``years`` records every year that lists it; ``in_current_catalogue`` is false for a course the
  current year dropped). Source data, read-only in the panel.
* ``course_workbooks``: the course-skill workbooks in ``xls/course``. Each row says "for goal G, course C supports
  skill label L, match score S". Labels become canonical skills (``kb.course_skill``):

    - planning headings listed in ``problem_a.json`` are dropped (Problem A);
    - variants named in ``course_skill_rules.json`` merge into one skill (Problem B);
    - labels that mean an engine skill become aliases of that ``sk_*`` id (Problem C);
    - labels equal after normalisation merge without an entry.

  ``kb.course_skill_mapping`` keeps, per course and skill, the best score over every goal (rows below
  ``min_match_score`` are not mapped) and turns the scores into weights that sum to 1 per course. The goals
  themselves are not stored here: goal -> skill requirements belong to the engine layer (pairs with the
  non-course goals are kept in ``goal_pairs.json`` for later). Edge rules become ``kb.catalogue_prereq``,
  deduplicated across goals.

References are by natural key: a course a workbook names that the catalogue does not have is stored and reported
as ``pending_reference`` (CLAUDE.md 9.1). Upserts are idempotent; a row missing from a new source gets
``invalid_at``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import Entity, PgStore, WriteCounts

from .xlsx import read_workbook

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "data" / "seed" / "course_workbooks" / "sources.json"
S, J = "scalar", "jsonb"


def _ent(table: str, key: str, **cols: str) -> Entity:
    return Entity(table, BaseModel, key, dict(cols))


COURSE = _ent("kb.catalogue_course", "code", catalogue_year=S, years=J, in_current_catalogue=S, dept=S, title=S,
              credits=J, credits_total=S, content=S, topics=J, textbooks=S, prerequisites=J, cross_listed=J,
              also_listed_in=J, source_file=S, source_page=S)
PREREQ = _ent("kb.catalogue_prereq", "id", course_code=S, prereq_code=S, strength=S, hard_group=S, expression=S)
WORKBOOK = _ent("kb.course_workbook", "source_key", file_name=S, goals=S, rows_read=S)
SKILL = _ent("kb.course_skill", "id", name=S, aliases=J)
MAPPING = _ent("kb.course_skill_mapping", "course_code,skill_id", weight=S)
ENTITIES = {e.table: e for e in (COURSE, PREREQ, WORKBOOK, SKILL, MAPPING)}


# ====================================================================== the catalogue
def read_catalogue(paths: list[Path], current_year: str) -> list[dict[str, Any]]:
    """One row per code; later files (later years) win."""
    by_code: dict[str, dict[str, Any]] = {}
    years: dict[str, list[str]] = defaultdict(list)
    for p in paths:
        doc = json.loads(p.read_text(encoding="utf-8"))
        for c in doc["courses"]:
            years[c["code"]].append(str(c.get("catalogue_year") or doc.get("catalogue_year")))
            by_code[c["code"]] = c
    rows = []
    for i, (code, c) in enumerate(sorted(by_code.items())):
        cred = c.get("credits") or {}
        src = c.get("source") or {}
        rows.append({
            "code": code, "catalogue_year": str(c["catalogue_year"]), "years": sorted(set(years[code])),
            "in_current_catalogue": current_year in years[code], "dept": c.get("dept") or "",
            "title": c.get("title") or code, "credits": cred,
            "credits_total": float(cred["C"]) if cred.get("C") is not None else None,
            "content": c.get("content") or "", "topics": c.get("topics") or [], "textbooks": c.get("references") or "",
            "prerequisites": c.get("prerequisites"), "cross_listed": c.get("cross_listed") or [],
            "also_listed_in": c.get("also_listed_in") or [], "source_file": src.get("file", ""),
            "source_page": src.get("page"),
            "extra": {k: v for k, v in c.items() if k not in _CATALOGUE_FIELDS}, "ord": i,
        })
    return rows


def add_textbooks(catalogue: list[dict[str, Any]], path: Path, run: Run) -> int:
    """Fill the textbooks of courses whose catalogue PDF lists none, from a curated supplement
    (``[{course_code, title, dept, textbooks}]``). A PDF's own reading list always wins; the row's ``extra`` names
    the supplement so the text stays traceable. Codes the catalogue lacks are recorded as rejects."""
    by_code = {r["code"]: r for r in catalogue}
    filled = 0
    for i, rec in enumerate(json.loads(path.read_text(encoding="utf-8"))):
        code, text = str(rec.get("course_code") or "").strip(), str(rec.get("textbooks") or "").strip()
        row = by_code.get(code)
        if row is None or not text:
            run.rejects.append({"row": i, "key": code, "reason": "not in the catalogue" if row is None else "no textbooks"})
            continue
        if row["textbooks"].strip():
            continue
        row["textbooks"] = text
        row["extra"] = {**row["extra"], "textbooks_source": _rel(path)}
        filled += 1
    return filled


_CATALOGUE_FIELDS = {"code", "catalogue_year", "dept", "title", "credits", "content", "topics", "references",
                     "prerequisites", "cross_listed", "also_listed_in", "source"}


# ====================================================================== the course-skill workbooks
@dataclass
class SkillRow:
    goal_id: str
    code: str               # "" for the source's "no course retained for this skill" placeholder rows
    label: str
    score: Optional[float]
    row: int


@dataclass
class Prereq:
    course_code: str
    prereq_code: str
    strength: int
    hard_group: Optional[str]
    expression: str
    goal_id: str


@dataclass
class CourseWorkbook:
    source_key: str
    path: Path
    goals: list[tuple[str, str]]
    rows: list[SkillRow]
    prereqs: list[Prereq]
    warnings: list[str] = field(default_factory=list)


def _first(rec: dict[str, str], *names: str) -> str:
    for n in names:
        if rec.get(n):
            return rec[n].strip()
    return ""


def _code(course_id: str) -> str:
    """'A1.1.1|CS640|C1375' -> 'CS640'; an unresolved reference 'A1.1.1|ESC111M|REF' keeps its code."""
    parts = course_id.split("|")
    return parts[1].strip() if len(parts) >= 3 else ""


def _num(s: str) -> Optional[float]:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def parse_workbook(path: Path, key: str) -> CourseWorkbook:
    sheets = read_workbook(path, only=lambda n: n in {"Goal summary", "Source courses", "Edge rules"})
    goals = [(g["Goal ID"], _first(g, "Goal", "Placement pathway")) for g in sheets["Goal summary"].table("Goal ID")]
    rows, warnings = [], []
    for r in sheets["Source courses"].table("Goal ID"):
        rows.append(SkillRow(r["Goal ID"], _code(r.get("Course ID", "")),
                             _first(r, "Skill group", "Exact skill label"), _num(r.get("Match score / 100", "")),
                             int(r["_row"])))
    prereqs = []
    for e in sheets["Edge rules"].table("Edge ID"):
        strength = _num(_first(e, "Importance (1–5)", "Strength (1–5)"))
        enabled = _first(e, "Enabled (Yes/No)", "Enabled (1/0)") in ("Yes", "1")
        target, pre = _code(e.get("Target ID", "")), _code(e.get("Prerequisite ID", ""))
        if strength not in (3, 5) or not target or not pre:
            warnings.append(f"{key} edge {e['Edge ID']}: unreadable (strength {strength}, {pre!r} -> {target!r})")
            continue
        if not enabled:
            continue
        group = _first(e, "Route note", "AND / OR group", "Roadmap note")
        hard = group if strength == 5 and re.match(r"^(AND|OR):", group) else None
        prereqs.append(Prereq(target, pre, int(strength), hard, _first(e, "Rationale", "Reason"), e["Goal ID"]))
    return CourseWorkbook(key, path, goals, rows, prereqs, warnings)


# ====================================================================== labels -> canonical course skills
def _norm(label: str) -> str:
    s = label.lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def course_skill_id(name: str) -> str:
    slug = _norm(name).replace(" ", "_")
    if len(slug) > 56:
        slug = slug[:48] + "_" + hashlib.sha1(slug.encode()).hexdigest()[:7]
    return f"cs_{slug}"


@dataclass
class SkillRules:
    engine: dict[str, str]           # sk_* id -> name
    drop: set[str]                   # normalised Problem A labels
    kb_links: dict[str, str]         # normalised label -> sk_* id
    merges: dict[str, str]           # normalised label -> canonical name
    min_score: float

    @classmethod
    def load(cls, cfg: dict[str, Any], repo: Path = REPO) -> "SkillRules":
        comp = json.loads((repo / cfg["engine_skills"]).read_text(encoding="utf-8"))
        pa = json.loads((repo / cfg["problem_a"]).read_text(encoding="utf-8"))
        rules = json.loads((repo / cfg["rules"]).read_text(encoding="utf-8"))
        return cls(engine={s["id"]: s["name"] for s in comp["skills"]},
                   drop={_norm(l["label"]) for l in pa["labels"]},
                   kb_links={_norm(k): v for k, v in rules.get("kb_links", {}).items()},
                   merges={_norm(k): v for k, v in rules.get("merges", {}).items()},
                   min_score=float(cfg.get("min_match_score", 50)))

    def resolve(self, label: str) -> tuple[Optional[str], str]:
        """(skill id, canonical name); (None, reason) for a label that is not a skill."""
        n = _norm(label)
        if not n:
            return None, "blank label"
        if n in self.drop:
            return None, "planning heading (problem_a.json)"
        if n in self.kb_links:
            sid = self.kb_links[n]
            return sid, self.engine.get(sid, sid)
        name = self.merges.get(n, label)
        return course_skill_id(name), name


# ====================================================================== rows for every table
def build(catalogue: list[dict[str, Any]], workbooks: list[CourseWorkbook], rules: SkillRules
          ) -> tuple[dict[str, list[dict[str, Any]]], list[str], dict[str, Any]]:
    """Rows for the course_workbooks run, warnings, and a summary."""
    known = {c["code"] for c in catalogue}
    warnings: list[str] = []
    for sid in rules.kb_links.values():
        if sid not in rules.engine:
            warnings.append(f"course_skill_rules.json links to {sid}, which is not an engine skill")
    skills: dict[str, dict[str, Any]] = {sid: {"name": name, "aliases": set()} for sid, name in rules.engine.items()}
    best: dict[tuple[str, str], float] = {}
    dropped: dict[str, int] = defaultdict(int)
    low = placeholders = 0
    for wb in workbooks:
        warnings += wb.warnings
        for r in wb.rows:
            sid, name = rules.resolve(r.label)
            if sid is None:
                dropped[name] += 1
                continue
            s = skills.setdefault(sid, {"name": name, "aliases": set()})
            s["aliases"].add(r.label)
            if not r.code:
                placeholders += 1
                continue
            if r.score is None or r.score < rules.min_score:
                low += 1
                continue
            k = (r.code, sid)
            best[k] = max(best.get(k, 0.0), r.score)
    by_course: dict[str, dict[str, float]] = defaultdict(dict)
    for (code, sid), score in best.items():
        by_course[code][sid] = score
    mapping = []
    for code in sorted(by_course):
        total = sum(by_course[code].values())
        for i, (sid, score) in enumerate(sorted(by_course[code].items(), key=lambda x: (-x[1], x[0]))):
            mapping.append({"course_code": code, "skill_id": sid, "weight": round(score / total, 4),
                            "extra": {"match_score": score}, "ord": i})
    pending = sorted(c for c in by_course if c not in known)
    warnings += [f"pending_reference: mapped course {c} is not in the catalogue" for c in pending]

    edges: dict[tuple[str, str], Prereq] = {}
    for wb in workbooks:
        for p in wb.prereqs:
            k = (p.course_code, p.prereq_code)
            old = edges.get(k)
            # the strongest evidence wins; ties keep the first seen (workbooks in config order)
            if old is None or p.strength > old.strength:
                edges[k] = p
    prereqs = []
    for i, ((course, pre), p) in enumerate(sorted(edges.items())):
        prereqs.append({"id": f"{course}<-{pre}", "course_code": course, "prereq_code": pre, "strength": p.strength,
                        "hard_group": p.hard_group, "expression": p.expression, "extra": {}, "ord": i})
        for code in (course, pre):
            if code not in known:
                warnings.append(f"pending_reference: prerequisite {course} <- {pre} names {code}, not in the catalogue")

    rows = {
        WORKBOOK.table: [{"source_key": wb.source_key, "file_name": wb.path.name, "goals": len(wb.goals),
                          "rows_read": len(wb.rows), "extra": {}, "ord": i} for i, wb in enumerate(workbooks)],
        SKILL.table: [{"id": sid, "name": s["name"], "aliases": sorted(s["aliases"]), "extra": {}, "ord": i}
                      for i, (sid, s) in enumerate(sorted(skills.items()))],
        MAPPING.table: mapping,
        PREREQ.table: prereqs,
    }
    mapped = set(by_course)
    summary = {
        "skills": len(skills), "engine_skills": len(rules.engine),
        "mapping_rows": len(mapping), "courses_mapped": len(mapped), "courses_mapped_in_catalogue": len(mapped & known),
        "catalogue_courses": len(known), "rows_below_min_score": low, "placeholder_rows": placeholders,
        "rows_dropped": dict(dropped), "prereqs": len(prereqs), "pending_courses": len(pending),
    }
    return rows, warnings, summary


# ====================================================================== write
def _write(store: PgStore, rows: dict[str, list[dict[str, Any]]], run: Run, source_type: str, dry_run: bool,
           full: bool = True) -> WriteCounts:
    counts = WriteCounts()
    c = store.conn()
    with c.transaction(force_rollback=dry_run):
        for table, rs in rows.items():
            store._upsert(c, ENTITIES[table], rs, counts, origin="ingest", run_id=run.id, source_type=source_type,
                          full=full)
    return counts


def load_all(store: PgStore, *, config: Path = CONFIG, repo: Path = REPO, dry_run: bool = False) -> dict[str, Any]:
    cfg = json.loads(config.read_text(encoding="utf-8"))
    out: dict[str, Any] = {"missing": []}

    cat_paths = [repo / p for p in cfg["catalogue"]]
    out["missing"] += [_rel(p) for p in cat_paths if not p.exists()]
    present = [p for p in cat_paths if p.exists()]
    supplement = repo / cfg["textbooks_supplement"] if cfg.get("textbooks_supplement") else None
    if supplement and not supplement.exists():
        out["missing"].append(_rel(supplement))
        supplement = None
    hashed = present + ([supplement] if supplement else [])
    run = Run(store, "catalogue", ",".join(cfg["catalogue"] + ([cfg["textbooks_supplement"]] if supplement else [])),
              file_hash(hashed), dry_run, origin="ingest")
    catalogue = read_catalogue(present, str(cfg.get("current_year", "")))
    if supplement:
        out["textbooks_supplemented"] = add_textbooks(catalogue, supplement, run)
    if cfg.get("title_fixes") and (repo / cfg["title_fixes"]).exists():
        from .titles import apply_to_catalogue  # titles imports this module
        out["titles_fixed"] = apply_to_catalogue(catalogue, repo / cfg["title_fixes"])
    run.rows_read = len(catalogue)
    # a missing year must not invalidate that year's courses; stubs other loaders added for codes the catalogue
    # lacks are carried along unchanged, and one is replaced (adopted) once the catalogue lists its code
    rows = catalogue + _stubs(store, {r["code"] for r in catalogue})
    out["catalogue"] = run.finish(_write(store, {COURSE.table: rows}, run, "institute", dry_run,
                                         full=len(present) == len(cat_paths)))

    wdir = repo / cfg["dir"]
    workbooks: list[CourseWorkbook] = []
    run = Run(store, "course_workbooks", _rel(wdir),
              file_hash([wdir / f for f in cfg["sources"] if (wdir / f).exists()]), dry_run, origin="ingest")
    for fname, key in cfg["sources"].items():
        path = wdir / fname
        if not path.exists():
            out["missing"].append(_rel(path))
            continue
        try:
            workbooks.append(parse_workbook(path, key))
        except Exception as e:  # noqa: BLE001  a bad file is recorded on the run, the others still load
            run.rejects.append({"row": None, "key": key, "reason": f"cannot read workbook: {e}"})
    rules = SkillRules.load(cfg, repo)
    rows, warnings, summary = build(catalogue, workbooks, rules)
    run.rows_read = sum(len(w.rows) + len(w.prereqs) for w in workbooks)
    run.rejects.extend({"row": None, "key": "course_workbooks", "reason": w} for w in warnings)
    complete = len(workbooks) == len(cfg["sources"])
    # the map is built across every workbook: only a complete load may invalidate rows
    out["course_workbooks"] = run.finish(_write(store, rows, run, "open_resource", dry_run, full=complete))
    out["summary"] = summary
    return out


def _stubs(store: PgStore, catalogue_codes: set[str]) -> list[dict[str, Any]]:
    """Live stub rows (``extra.stub``, e.g. from the skill rubric) for codes the catalogue does not list, as rows
    equal to what is stored, so a full catalogue load leaves them unchanged."""
    cols = list(COURSE.columns) + ["extra", "ord"]
    out = []
    for r in store.conn().execute("SELECT * FROM kb.catalogue_course WHERE invalid_at IS NULL AND source_type <> "
                                  "'institute' AND (extra->>'stub')::boolean IS TRUE").fetchall():
        if r["code"] not in catalogue_codes:
            out.append({"code": r["code"], **{c: r[c] for c in cols}})
    return out


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(p)


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url
    from backend.app.db.migrate import migrate

    ap = argparse.ArgumentParser(prog="backend.app.ingest.courses")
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
    for name in ("catalogue", "course_workbooks"):
        r = out[name]
        print(f"{name:16} run {r['run_id']} {r['status']:16}{' (dry run)' if a.dry_run else ''} read {r['rows_read']:5}"
              f"  +{r['inserted']} ~{r['updated']} ={r['unchanged']} -{r['invalidated']} conflicts {r['conflicts']} "
              f"warnings {r['rejected']}")
        for x in r["rejects"][:a.warnings]:
            print(f"     {x['reason']}")
    print(json.dumps(out["summary"], indent=2))
    return 1 if any(out[n]["status"] == "failed" for n in ("catalogue", "course_workbooks")) else 0


if __name__ == "__main__":
    raise SystemExit(main())
