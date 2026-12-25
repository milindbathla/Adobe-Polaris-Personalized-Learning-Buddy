"""Institute-wide engine courses and UG programmes (KB_COURSE_DC_DE_OE_SOLUTION.md, decision D48).

    python -m backend.app.ingest.engine_courses load [--dry-run]          (make engine-courses[-dry])

Fills the engine KB tables the recommender reads (``kb.course``, ``kb.programme``, plus the course of every
``kb.topic`` and the rule settings for real credits) from the partitions already ingested into Postgres:
``kb.catalogue_course`` (titles, departments, credits), ``kb.offering`` (terms), ``kb.catalogue_prereq`` (hard
prerequisites), ``kb.course_skill_mapping`` (engine skills a course teaches), ``kb.minor_course`` (Minor courses),
and the UG templates in the programmes file named in data/seed/engine_courses/sources.json. Promoting catalogue rows
into the engine KB is an ingestion step, not a hand edit (CLAUDE.md 9.1).

A course's DC / DE / OE slot depends on the student's programme, so it is not stored as one value. Each course
keeps an intrinsic ``type`` (IC, ESO, SCHEME, HSS by code prefix or department; DC when its own department's
template lists it; DE otherwise) and two extra fields the engines resolve per student
(recommendation_system.src.models.effective_course_type):

  template_semesters  {programme_id: semester, template_id: semester} for every template that lists the course;
  slot_for            {programme_id: slot type} where a programme gives the course a fixed slot: its template
                      category, DC_ALT, or one of the default B.Tech ChE pools of kb_builder.engine_kb (D9).

The B.Tech ChE courses, programme and topic moves come from kb_builder.engine_kb unchanged (its template-correct
KB, D9); every other catalogue course and template is added around it. A catalogue course with no credits anywhere
(catalogue, template or offering) is not loaded and is counted on the run. A hard prerequisite counts only when it
names a loaded course and does not close a cycle; the rest are pending references, counted. The engine's default
programme is the first template listed (ord 0): the engine plans with one programme's slots (PgStore.load_kb).

Idempotent upsert by natural key with history; an admin edit is never overwritten (a conflict). ``kb.course`` and
``kb.programme`` are full loads: a row the new build no longer has is invalidated, never deleted. Topics and rule
settings are upserted only for the keys this build writes. Before commit the loaded KB is built into a
KnowledgeGraph; an integrity problem fails the run and nothing is written.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src import kb_sources
from recommendation_system.src.graph import resolve_code, respell_expr
from recommendation_system.src.models import Course, Programme, Teach, Topic
from recommendation_system.src.pg_store import KB_ENTITIES, PROGRAMME, Entity, PgStore, WriteCounts, _JSONB

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "data" / "seed" / "engine_courses" / "sources.json"
PARTITION = "engine_courses"
COURSE = next(e for e, _, attr in KB_ENTITIES if attr == "courses")
TOPIC = next(e for e, _, attr in KB_ENTITIES if attr == "topics")
SETTING = Entity("kb.rule_setting", BaseModel, "name", {"value": _JSONB})
CODE = re.compile(r"^[A-Z]{2,5}\d{3}[A-Z]?$")
FIXED = ("IC", "ESO", "SCHEME", "HSS")


def _num(s: Any) -> int:
    m = re.match(r"\s*(\d+)", str(s or ""))
    return int(m.group(1)) if m else 0


def _prefix(code: str) -> str:
    return re.match(r"[A-Z]*", code).group()


def _title(t: str) -> str:
    t = re.sub(r"\s+", " ", t or "").strip()
    return t.title() if t.isupper() else t


# ---------------------------------------------------------------------------------------------- pure build
def category(code: str, dept: str, cfg: dict[str, Any]) -> Optional[str]:
    """IC / ESO / SCHEME by the longest matching code prefix, HSS by department; None for a departmental course."""
    best = max((p for p in cfg["categories"] if code.startswith(p)), key=len, default=None)
    if best:
        return cfg["categories"][best]
    return "HSS" if dept == "HSS" else None


def template_entries(tpl: dict[str, Any]) -> tuple[list[tuple[int, dict[str, Any]]], int]:
    """(semester, entry) in template order. A TEXT row that is exactly a course code (a PDF cell the parser could not
    split) counts as that course; other TEXT rows are returned as a count, for the programme's quality note."""
    out, garbled = [], 0
    for label, entries in tpl["semesters"].items():
        sem = int(re.search(r"\d+", label).group())
        for e in entries:
            if e["kind"] == "TEXT":
                raw = re.sub(r"\s+", "", e.get("raw") or "")
                if CODE.match(raw):
                    out.append((sem, {"kind": "COURSE", "code": raw, "credits": None, "from_text": True}))
                else:
                    garbled += 1
            else:
                out.append((sem, e))
    return out, garbled


def programme_row(tpl: dict[str, Any], pid: str, entries: list[tuple[int, dict[str, Any]]],
                  slot_of: dict[str, str], credits_of: dict[str, int], garbled: int) -> Programme:
    """kb_builder.engine_kb's slot arithmetic for any template: template courses add to their slot type, scheme 1
    and 3 are SCHEME courses, schemes 2/4/5/6 and HSS slots are HSS, elective slots keep their type and their
    semester count goes to ``slot_schedule``."""
    slot_credits: dict[str, int] = defaultdict(int)
    schedule: dict[str, dict[str, int]] = defaultdict(dict)
    by_sem: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for sem, e in entries:
        by_sem[sem].append(e)
    for sem, e in entries:
        kind = e["kind"]
        if kind == "COURSE":
            slot_credits[slot_of[e["code"]]] += _num(e.get("credits")) or credits_of.get(e["code"], 0)
        elif kind == "SCHEME" and e.get("scheme") in (1, 3):
            slot_credits["SCHEME"] += _num(e.get("credits"))
        elif kind == "SLOT" or (kind == "SCHEME" and e.get("scheme") in (2, 4, 5, 6)):
            st = "HSS" if (e.get("slot_type") == "HSS" or kind == "SCHEME") else e.get("slot_type")
            if st == "HSS" and kind == "SLOT" and any(x["kind"] == "SCHEME" for x in by_sem[sem]):
                continue  # the template lists HSS-I / HSS-II both as a SLOT and as its SCHEME row
            slot_credits[st] += _num(e.get("credits") or 9)
            schedule[st][str(sem)] = schedule[st].get(str(sem), 0) + 1
        elif kind == "ALTERNATIVE":
            slot_credits["DC_ALT"] = 9
            schedule["DC_ALT"][str(sem)] = 1
    kind = "B.Tech" if tpl.get("programme_type") == "BT" else "B.S."
    subject = re.sub(r"^Template for \w+ Program(me)? in ", "", tpl.get("title") or "").strip() or tpl["dept"]
    return Programme(id=pid, name=f"{kind} in {subject}", total_credits_required=sum(slot_credits.values()),
                     duration_terms=8,
                     slots=[{"id": f"slot_{k.lower()}", "type": k, "credits": v} for k, v in sorted(slot_credits.items())],
                     template_id=tpl["id"], dept=tpl["dept"], slot_schedule=dict(schedule), notes=tpl.get("notes"),
                     template_quality={"garbled_text_rows": garbled,
                                       "courses": sum(1 for _, e in entries if e["kind"] == "COURSE")})


def _acyclic_add(adj: dict[str, set[str]], a: str, b: str) -> bool:
    """Add edge a -> b (a needs b) unless b already reaches a."""
    seen, stack = set(), [b]
    while stack:
        n = stack.pop()
        if n == a:
            return False
        if n not in seen:
            seen.add(n)
            stack.extend(adj.get(n, ()))
    adj[a].add(b)
    return True


def build(inputs: dict[str, Any], cfg: dict[str, Any], che: dict[str, Any]) -> dict[str, Any]:
    """Rows for kb.course, kb.programme, kb.topic and kb.rule_setting, plus a summary. ``inputs`` holds the
    database partitions (see ``read_inputs``), ``che`` the output of kb_builder.engine_kb.build()."""
    cat: dict[str, dict[str, Any]] = inputs["catalogue"]
    templates = {t["id"]: t for t in inputs["templates"]}
    order = [tid for tid in cfg["templates"] if tid in templates]
    summary: dict[str, Any] = {"templates_missing": [tid for tid in cfg["templates"] if tid not in templates]}

    # department of every code: the catalogue's, else the department most catalogue codes with its prefix have
    votes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for code, r in cat.items():
        if r.get("dept"):
            votes[_prefix(code)][r["dept"]] += 1
    by_prefix = {p: max(v.items(), key=lambda kv: (kv[1], kv[0]))[0] for p, v in votes.items()}

    def dept_of(code: str) -> str:
        return (cat.get(code) or {}).get("dept") or by_prefix.get(_prefix(code)) or _prefix(code)

    # A template or the ChE KB may name a course by a code the catalogue spells with another trailing letter
    # (MTH111 -> MTH111M, CHE655A -> CHE655, D115): its semester and slot go to the catalogue's course
    respelled: dict[str, str] = {}

    def spell(code: str, credits: Any = None) -> str:
        new = resolve_code(code, cat)
        theirs = _num((cat.get(new) or {}).get("credits_total"))
        if new == code or (_num(credits) and theirs and _num(credits) != theirs):  # other credits: another course
            return code
        respelled[code] = new
        return new

    che_rows = {c["code"]: c for c in che["structure"]["courses"] if spell(c["code"], c.get("credits")) == c["code"]}
    for c in che["structure"]["courses"]:
        code = spell(c["code"], c.get("credits"))
        che_rows.setdefault(code, {**c, "code": code, "prereq_expr": respell_expr(c.get("prereq_expr"), cat)})
    che_pid = cfg["templates"].get("CHE:BT")

    # ---- templates: semester and slot of every course per programme
    tsem: dict[str, dict[str, int]] = defaultdict(dict)
    slot_for: dict[str, dict[str, str]] = defaultdict(dict)
    tcredits: dict[str, int] = {}
    tparity: dict[str, set[str]] = defaultdict(set)
    per_tpl: dict[str, tuple[list[tuple[int, dict[str, Any]]], int]] = {}
    for tid in order:
        tpl, pid = templates[tid], cfg["templates"][tid]
        entries, garbled = template_entries(tpl)
        entries = [(sem, {**e, "code": spell(e["code"], e.get("credits"))} if e["kind"] == "COURSE" else e)
                   for sem, e in entries]
        per_tpl[tid] = (entries, garbled)
        for sem, e in entries:
            if e["kind"] != "COURSE":
                continue
            code = e["code"]
            tsem[code].setdefault(pid, sem)
            tsem[code].setdefault(tid, sem)
            fixed = category(code, dept_of(code), cfg)
            slot_for[code].setdefault(pid, fixed if fixed in ("IC", "ESO", "SCHEME") else "DC")
            if _num(e.get("credits")):
                tcredits.setdefault(code, _num(e.get("credits")))
            tparity[code].add("ODD" if sem % 2 else "EVEN")
    # the ChE template-correct KB (D9) decides ChE's own slots, pools and DC_ALT options
    if che_pid:
        for code, r in che_rows.items():
            slot_for[code][che_pid] = r["type"]
            if r.get("template_semester"):
                tsem[code][che_pid] = int(r["template_semester"])
                tsem[code]["CHE:BT"] = int(r["template_semester"])

    # ---- courses
    def credits_of(code: str) -> int:
        if code in che_rows:
            return int(che_rows[code]["credits"] or 0)
        r = cat.get(code) or {}
        cr = r.get("credits") if isinstance(r.get("credits"), dict) else {}
        return int(tcredits.get(code) or r.get("credits_total") or _num(cr.get("C")) or inputs["offered_credits"].get(code)
                   or 0)

    codes = sorted(set(cat) | set(tsem) | set(che_rows))
    loaded = {c for c in codes if credits_of(c) > 0}
    summary["no_credits"] = sorted(set(codes) - loaded)
    adj: dict[str, set[str]] = defaultdict(set)
    pending_prereqs = cycles = 0
    courses: list[Course] = []
    for code in sorted(loaded):
        r, base = cat.get(code) or {}, che_rows.get(code) or {}
        dept = dept_of(code)
        intrinsic = category(code, dept, cfg) or ("DC" if any(
            tpl_id for tpl_id in tsem.get(code, {}) if ":" in tpl_id and tpl_id.split(":")[0] == dept) else "DE")
        offered = base.get("offered_in") or sorted(inputs["parity"].get(code) or tparity.get(code) or [])
        assumed = not offered
        expr = base.get("prereq_expr")
        if expr is None:
            pre = []
            for p in (spell(x) for x in inputs["hard_prereqs"].get(code, [])):
                if p in loaded and p != code and _acyclic_add(adj, code, p):
                    pre.append(p)
                elif p in loaded and p != code:
                    cycles += 1
                else:
                    pending_prereqs += 1
            expr = ({"AND": pre} if len(pre) > 1 else pre[0]) if pre else None
        elif isinstance(expr, str) and not _acyclic_add(adj, code, expr):
            expr, cycles = None, cycles + 1
        extra: dict[str, Any] = {
            "template_semesters": dict(sorted(tsem.get(code, {}).items())),
            "slot_for": dict(sorted(slot_for.get(code, {}).items())),
            "earliest_semester": int(base.get("earliest_semester") or cfg["earliest_semester"].get(intrinsic, 0)),
        }
        if base.get("prereq_source"):
            extra["prereq_source"] = base["prereq_source"]
        if inputs["minors"].get(code):
            extra["minor_ids"] = inputs["minors"][code]
        if assumed:
            extra["offered_in_assumed"] = True
        if r:
            extra["catalogue_year"] = r.get("catalogue_year")
        else:
            extra["catalogue_missing"] = True  # a template course the catalogue does not describe
        title = base.get("title") or _title(r.get("title") or "") or (
            f"Institute core {code}" if intrinsic == "IC" else code)
        courses.append(Course(code=code, title=title, dept=dept, credits=credits_of(code), type=intrinsic,
                              offered_in=offered or ["ODD", "EVEN"], prereq_expr=expr, anti_req=[],
                              timetable_slot=None, **extra))
    summary.update(courses=len(courses), pending_prereqs=pending_prereqs, prereq_cycles_dropped=cycles,
                   by_type=dict(sorted(defaultdict(int, {t: sum(1 for c in courses if c.type == t)
                                                         for t in {c.type for c in courses}}).items())),
                   offered_assumed=sum(1 for c in courses if (c.model_extra or {}).get("offered_in_assumed")),
                   respelled=dict(sorted(respelled.items())))

    # ---- programmes: ChE exactly as engine_kb builds it (ord 0), then every other template
    programmes: list[Programme] = []
    slot_of = {}
    for tid in order:
        pid = cfg["templates"][tid]
        entries, garbled = per_tpl[tid]
        if tid == "CHE:BT" and che_pid:
            p = dict(che["structure"]["programme"])
            p.update(dept="CHE", template_quality={"garbled_text_rows": garbled, "courses": sum(
                1 for _, e in entries if e["kind"] == "COURSE")})
            programmes.append(Programme.model_validate(p))
            continue
        slot_of = {e["code"]: slot_for[e["code"]][pid] for _, e in entries if e["kind"] == "COURSE"}
        programmes.append(programme_row(templates[tid], pid, entries, slot_of,
                                        {c.code: c.credits for c in courses}, garbled))
    summary["programmes"] = [p.id for p in programmes]

    # ---- topics: the placeholder topics on their real courses (engine_kb's TOPIC_COURSE), and one topic per course
    # that teaches engine skills, so G1 can propose any mapped institute course for a goal gap
    mcfg = kb_sources.settings()["minor_courses"]
    known = {c.code for c in courses}
    topics: list[Topic] = []
    taught = set()
    for t in inputs["placeholder_topics"]:
        row = next((x for x in che["competency"]["topics"] if x["id"] == t["id"]), None)
        new = resolve_code((row or {}).get("course_code"), known)
        topics.append(Topic.model_validate({**t, "course_code": new if new in known else None}))
        if new in known:
            taught.add(new)
    skills = set(inputs["engine_skills"])
    for code in sorted(known - taught):
        teach = [(k, w) for k, w in inputs["skill_map"].get(code, []) if k in skills]
        if not teach:
            continue
        teach.sort(key=lambda kw: (-kw[1], kw[0]))
        c = next(x for x in courses if x.code == code)
        topics.append(Topic(id=f"topic:{code}", course_code=code, title=c.title,
                            study_hours=kb_sources.course_topic_hours(c.credits),
                            prep_hours=kb_sources.prep_hours(kb_sources.course_topic_hours(c.credits)),
                            teaches=[Teach(skill_id=k, target_level=mcfg["target_level"], weight=max(0.05, w))
                                     for k, w in teach[:mcfg["max_skills"]]]))
    summary["topics"] = {"moved": len(inputs["placeholder_topics"]), "course_topics": len(topics) - len(
        inputs["placeholder_topics"])}
    return {"courses": courses, "programmes": programmes, "topics": topics,
            "rules": cfg["rules"], "summary": summary}


# ---------------------------------------------------------------------------------------------- database
def read_inputs(c: Any, cfg: dict[str, Any], repo: Path = REPO) -> dict[str, Any]:
    cat = {r["code"]: dict(r) for r in c.execute(
        "SELECT code, title, dept, credits, credits_total, catalogue_year FROM kb.catalogue_course "
        "WHERE invalid_at IS NULL ORDER BY code")}
    parity: dict[str, set[str]] = defaultdict(set)
    offered_credits: dict[str, int] = {}
    for r in c.execute("SELECT coalesce(catalogue_code, code) AS code, parity, credits FROM kb.offering "
                       "WHERE invalid_at IS NULL ORDER BY 1, 2"):
        if r["parity"] in ("ODD", "EVEN"):
            parity[r["code"]].add(r["parity"])
        if r["credits"] and r["code"] not in offered_credits:
            offered_credits[r["code"]] = int(float(r["credits"]))
    hard: dict[str, list[str]] = defaultdict(list)
    for r in c.execute("SELECT course_code, prereq_code FROM kb.catalogue_prereq WHERE invalid_at IS NULL AND "
                       "strength = 5 ORDER BY course_code, prereq_code"):
        hard[r["course_code"]].append(r["prereq_code"])
    skill_map: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for r in c.execute("SELECT course_code, skill_id, weight FROM kb.course_skill_mapping WHERE invalid_at IS NULL "
                       "ORDER BY course_code, skill_id"):
        skill_map[r["course_code"]].append((r["skill_id"], float(r["weight"] or 0.0)))
    minors: dict[str, list[str]] = defaultdict(list)
    if c.execute("SELECT to_regclass('kb.minor_course') AS t").fetchone()["t"] is not None:
        for r in c.execute("SELECT DISTINCT mc.course_code, mc.minor_id FROM kb.minor_course mc JOIN kb.minor m ON "
                           "m.minor_id = mc.minor_id AND m.invalid_at IS NULL WHERE mc.invalid_at IS NULL AND "
                           "mc.reference_status = 'resolved' ORDER BY 1, 2"):
            minors[r["course_code"]].append(r["minor_id"])
    skills = [r["id"] for r in c.execute("SELECT id FROM kb.skill WHERE invalid_at IS NULL ORDER BY id")]
    placeholder = json.loads((repo / "recommendation_system" / "data" / "kb" / "competency.json")
                             .read_text(encoding="utf-8"))["topics"]
    progs = json.loads((repo / cfg["programmes_file"]).read_text(encoding="utf-8"))
    return {"catalogue": cat, "parity": parity, "offered_credits": offered_credits, "hard_prereqs": hard,
            "skill_map": skill_map, "minors": minors, "engine_skills": skills, "placeholder_topics": placeholder,
            "templates": progs["templates"]}


def _verify(store: PgStore) -> None:
    """Build the KB the engines will read, inside the load's transaction: an integrity problem raises."""
    from recommendation_system.src.graph import KnowledgeGraph

    store._derived = None
    KnowledgeGraph(store.load_kb())


def load(store: PgStore, *, config: Path = CONFIG, repo: Path = REPO, dry_run: bool = False) -> dict[str, Any]:
    """Returns {missing, run, summary, kb_rebuilt}."""
    from kb_builder import engine_kb

    cfg = json.loads(config.read_text(encoding="utf-8"))
    progs = repo / cfg["programmes_file"]
    out: dict[str, Any] = {"missing": [], "run": None, "summary": {}, "kb_rebuilt": None}
    if not progs.exists():
        out["missing"].append(cfg["programmes_file"])
        return out
    run = Run(store, cfg["source_key"], cfg["programmes_file"], file_hash([progs, config]), dry_run, origin="ingest")
    c = store.conn()
    counts = WriteCounts()
    try:
        inputs = read_inputs(c, cfg, repo)
        built = build(inputs, cfg, engine_kb.build())
        run.rows_read = len(inputs["catalogue"])
        run.rejects += [{"row": None, "key": k, "reason": "no credits in the catalogue, templates or offerings"}
                        for k in built["summary"]["no_credits"]]
        with c.transaction(force_rollback=dry_run):
            src = cfg["source_type"]
            store._upsert(c, COURSE, [COURSE.to_row(x, i) for i, x in enumerate(built["courses"])], counts,
                          origin="ingest", run_id=run.id, source_type=src, full=True)
            # list order is ord: the default programme (ord 0) is the one PgStore.load_kb gives the engine
            store._upsert(c, PROGRAMME, [PROGRAMME.to_row(p, i) for i, p in enumerate(built["programmes"])], counts,
                          origin="ingest", run_id=run.id, source_type=src, full=True)
            store._upsert(c, TOPIC, [TOPIC.to_row(x, i) for i, x in enumerate(built["topics"])], counts,
                          origin="ingest", run_id=run.id, source_type=src, full=False)
            store._upsert(c, SETTING, [{"name": k, "value": v, "extra": {}, "ord": i}
                                       for i, (k, v) in enumerate(built["rules"].items())], counts,
                          origin="ingest", run_id=run.id, source_type=src, full=False)
            _verify(store)
    except Exception as e:  # noqa: BLE001  a failed build or integrity check fails its run; nothing is written
        out["run"] = run.finish(WriteCounts(), failed=str(e)[:2000])
        out["error"] = str(e)
        return out
    finally:
        store._derived = None
    out["run"] = run.finish(counts)
    summary = {k: v for k, v in built["summary"].items() if k != "no_credits"}
    summary["no_credits"] = len(built["summary"]["no_credits"])
    store.conn().execute("UPDATE ingest.ingest_run SET detail = detail || %s WHERE id = %s",
                         (Jsonb({"summary": summary}), run.id))
    out["summary"] = summary
    if counts.changed and not dry_run:  # one change event per run, never one per row (CLAUDE.md 9.2)
        out["kb_rebuilt"] = {"partition": PARTITION, "by_table": counts.by_table}
    return out


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.ingest.engine_courses")
    ap.add_argument("cmd", choices=["load"])
    ap.add_argument("--dry-run", action="store_true")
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
        print(f"engine courses: +{r['inserted']} ~{r['updated']} ={r['unchanged']} -{r['invalidated']} "
              f"conflicts {r['conflicts']} rejected {r['rejected']} ({r['status']}{', dry run' if a.dry_run else ''})")
        s = out["summary"]
        if s:
            print(f"  {s['courses']} courses {s['by_type']}; {len(s['programmes'])} programmes; topics {s['topics']}")
            print(f"  not loaded (no credits): {s['no_credits']}; pending prerequisites {s['pending_prereqs']}, "
                  f"cycles dropped {s['prereq_cycles_dropped']}; offered terms assumed {s['offered_assumed']}")
        if r["status"] == "failed":
            print(f"  failed: {out.get('error', '')[:3000]}")
    return 0 if r and r["status"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
