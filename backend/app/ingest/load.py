"""Ingest the goal-taxonomy workbooks into Postgres (docs/assessment_non_course_evidence.md, section 3).

    python -m backend.app.ingest.load                 # every workbook listed in data/seed/goal_workbooks/sources.json
    python -m backend.app.ingest.load --dry-run       # counts and warnings only, nothing written
    python -m backend.app.ingest.load --dir path/to/workbooks

One ``ingest.ingest_run`` per workbook (entity ``goal_workbook:<key>``), plus one for the canonical non-course
skills they share (entity ``noncourse_skill``). Upserts are by natural key and scoped to the workbook, so loading
the same file twice changes nothing and a row missing from a new version of a file gets ``invalid_at``. The engine
KB must be loaded first: course links are checked against ``kb.skill``.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import Entity, PgStore, WriteCounts

from .graph import GEdge, Graph
from .mapping import CONFIG_DIR, Mapping, Rules, goal_merge_targets, map_topic
from .workbooks import Workbook, parse

REPO = Path(__file__).resolve().parents[3]
KB_MAPPINGS = REPO / "data" / "student_state" / "mappings" / "kb_mappings.json"
S, J = "scalar", "jsonb"


def _ent(table: str, key: str, **cols: str) -> Entity:
    return Entity(table, BaseModel, key, dict(cols))


WORKBOOK = _ent("kb.goal_workbook", "source_key", file_name=S, family=S, goals=S, topics=S, edges=S)
GOAL = _ent("kb.workbook_goal", "id", source_key=S, code=S, name=S, note=S, merged_into=S)
TOPIC = _ent("kb.workbook_topic", "id", source_key=S, goal_id=S, code=S, title=S, skill_label=S,
             workbook_skill_id=S, scope=S, subtopics=S, demonstration=S, resources=J)
EDGE = _ent("kb.workbook_edge", "id", source_key=S, goal_id=S, prereq_topic_id=S, target_topic_id=S, strength=S,
            hard_group=S, enabled=S, rationale=S, route_note=S, evidence_basis=S, reference_ids=J)
REFERENCE = _ent("kb.workbook_reference", "id", source_key=S, title=S, url=S, note=S, accessed=S)
MAPPING = _ent("kb.topic_skill_mapping", "topic_id", source_key=S, noncourse_skill_id=S, course_links=J,
               evidence_class=S)
GRAPH = _ent("kb.workbook_topic_graph", "topic_id", source_key=S, goal_id=S, hard_wave=S, suggested_wave=S,
             hard_groups=J, ancestors=J)
NC_SKILL = _ent("kb.noncourse_skill", "id", name=S, aliases=J, goals=J)
ENTITIES = {e.table: e for e in (WORKBOOK, GOAL, TOPIC, EDGE, REFERENCE, MAPPING, GRAPH, NC_SKILL)}


def _row(key_col: str, key: Any, ord_: int, extra: Optional[dict] = None, **data: Any) -> dict[str, Any]:
    return {key_col: key, **data, "extra": extra or {}, "ord": ord_}


def build(wb: Workbook, rules: Rules, kb_skills: set[str], merges: dict[str, Optional[str]]
          ) -> tuple[dict[str, list[dict]], list[Mapping], list[str]]:
    """All rows for one workbook, its mappings, and warnings (wave mismatches, cycles, dropped links)."""
    warnings = list(wb.warnings)
    k = wb.source_key
    rows: dict[str, list[dict]] = {
        WORKBOOK.table: [_row("source_key", k, 0, file_name=wb.path.name, family=wb.family, goals=len(wb.goals),
                        topics=len(wb.topics), edges=len(wb.edges))],
        GOAL.table: [_row("id", g.id, g.ord, source_key=k, code=g.code, name=g.name, note=g.note,
                    merged_into=merges.get(g.id)) for g in wb.goals],
        TOPIC.table: [_row("id", t.id, t.ord, t.extra, source_key=k, goal_id=t.goal_id, code=t.code, title=t.title,
                     skill_label=t.skill_label, workbook_skill_id=t.workbook_skill_id, scope=t.scope,
                     subtopics=t.subtopics, demonstration=t.demonstration, resources=t.resources)
                for t in wb.topics],
        EDGE.table: [_row("id", e.id, e.ord, source_key=k, goal_id=e.goal_id, prereq_topic_id=e.prereq,
                    target_topic_id=e.target, strength=e.strength, hard_group=e.hard_group, enabled=e.enabled,
                    rationale=e.rationale, route_note=e.route_note, evidence_basis=e.evidence_basis,
                    reference_ids=e.reference_ids) for e in wb.edges],
        REFERENCE.table: [_row("id", r.id, r.ord, source_key=k, title=r.title, url=r.url, note=r.note, accessed=r.accessed)
                    for r in wb.references],
        MAPPING.table: [], GRAPH.table: [],
    }
    mappings = [map_topic(t, rules, kb_skills) for t in wb.topics]
    for m in mappings:
        warnings += m.warnings
    rows[MAPPING.table] = [_row("topic_id", m.topic_id, i, source_key=k, noncourse_skill_id=m.noncourse_skill_id,
                          course_links=m.course_links, evidence_class=m.evidence_class)
                     for i, m in enumerate(mappings)]
    by_goal = defaultdict(list)
    for t in wb.topics:
        by_goal[t.goal_id].append(t)
    for g in wb.goals:
        topics = by_goal.get(g.id, [])
        graph = Graph([t.id for t in topics], [GEdge(e.prereq, e.target, e.strength, e.hard_group)
                                               for e in wb.edges if e.goal_id == g.id and e.enabled])
        warnings += [f"{g.id}: edge {e.prereq} -> {e.target} closes a cycle, ignored" for e in graph.cycles]
        for t in topics:
            tg = graph.topic(t.id)
            hard, sugg = wb.study_flow.get(t.id, (None, None))
            if (hard is not None and hard != tg.hard_wave) or (sugg is not None and sugg != tg.suggested_wave):
                warnings.append(f"{t.id}: waves (hard {tg.hard_wave}, suggested {tg.suggested_wave}) differ from "
                                f"the workbook's Study flow ({hard}, {sugg})")
            rows[GRAPH.table].append(_row("topic_id", t.id, t.ord, source_key=k, goal_id=g.id, hard_wave=tg.hard_wave,
                                    suggested_wave=tg.suggested_wave, hard_groups=tg.hard_groups,
                                    ancestors=tg.ancestors))
    return rows, mappings, warnings


def _write(store: PgStore, rows: dict[str, list[dict]], run: Run, scope: Optional[tuple[str, Any]],
           dry_run: bool, full: bool = True) -> WriteCounts:
    counts = WriteCounts()
    c = store.conn()
    with c.transaction(force_rollback=dry_run):
        for table, rs in rows.items():
            store._upsert(c, ENTITIES[table], rs, counts, origin="ingest", run_id=run.id, source_type="open_resource",
                          full=full, where=scope)
    return counts


def _kb_ids(store: PgStore, table: str) -> set[str]:
    return {r["id"] for r in store.conn().execute(f"SELECT id FROM {table} WHERE invalid_at IS NULL")}


def load_all(store: PgStore, workbook_dir: Optional[Path] = None, *, config_dir: Path = CONFIG_DIR,
             dry_run: bool = False) -> dict[str, Any]:
    cfg = json.loads((config_dir / "sources.json").read_text(encoding="utf-8"))
    wdir = workbook_dir or (REPO / cfg.get("dir", "xls"))
    kb_skills = _kb_ids(store, "kb.skill")
    if not kb_skills:
        raise RuntimeError("engine KB not loaded (kb.skill is empty): run python -m backend.app.seed.recommender")
    survey = set(json.loads(KB_MAPPINGS.read_text(encoding="utf-8")).get("goal_order", [])) if KB_MAPPINGS.exists() \
        else set()
    merges, merge_warn = goal_merge_targets(cfg.get("goal_merges", {}), _kb_ids(store, "kb.goal_profile"), survey)
    rules = Rules.load(config_dir)
    out: dict[str, Any] = {"workbooks": {}, "missing": [], "merge_warnings": merge_warn}
    nc: dict[str, dict[str, Any]] = {}
    for fname, key in cfg["sources"].items():
        path = wdir / fname
        if not path.exists():
            out["missing"].append(str(path))
            continue
        run = Run(store, f"goal_workbook:{key}", _rel(path), file_hash([path]), dry_run, origin="ingest")
        try:
            wb = parse(path, key)
            rows, mappings, warnings = build(wb, rules, kb_skills, merges)
        except Exception as e:  # noqa: BLE001  a bad file fails its run, recorded, not a crash
            run.rejects.append({"row": None, "key": key, "reason": f"cannot read workbook: {e}"})
            out["workbooks"][key] = run.finish(WriteCounts(), failed=str(e))
            continue
        run.rows_read = sum(len(v) for v in rows.values())
        run.rejects.extend({"row": None, "key": key, "reason": w} for w in warnings)
        out["workbooks"][key] = run.finish(_write(store, rows, run, ("source_key", key), dry_run))
        labels = {t.id: (t.skill_label, t.goal_id) for t in wb.topics}
        for m in mappings:
            label, goal = labels[m.topic_id]
            s = nc.setdefault(m.noncourse_skill_id, {"name": label, "aliases": set(), "goals": set()})
            s["aliases"].add(label)
            s["goals"].add(goal)
    complete = not out["missing"] and all(r["status"] != "failed" for r in out["workbooks"].values())
    run = Run(store, "noncourse_skill", _rel(config_dir / "sources.json"),
              file_hash([wdir / f for f in cfg["sources"] if (wdir / f).exists()]), dry_run, origin="ingest")
    run.rows_read = len(nc)
    rows = {NC_SKILL.table: [_row("id", sid, i, name=s["name"], aliases=sorted(s["aliases"]), goals=sorted(s["goals"]))
                       for i, (sid, s) in enumerate(sorted(nc.items()))]}
    # canonical skills are shared: only a load of every workbook may invalidate ones no longer used
    out["noncourse_skill"] = run.finish(_write(store, rows, run, None, dry_run, full=complete))
    return out


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(p)


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url
    from backend.app.db.migrate import migrate

    ap = argparse.ArgumentParser(prog="backend.app.ingest.load")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--dir", help="folder holding the workbooks (default: sources.json 'dir')")
    ap.add_argument("--warnings", type=int, default=5, help="warnings to print per run")
    a = ap.parse_args(argv)
    url = database_url()
    migrate(url)
    store = PgStore(url)
    try:
        out = load_all(store, Path(a.dir) if a.dir else None, dry_run=a.dry_run)
    finally:
        store.close()
    for w in out["merge_warnings"]:
        print(f"goal merge: {w}")
    for p in out["missing"]:
        print(f"missing workbook (skipped): {p}")
    for name, r in [*out["workbooks"].items(), ("noncourse_skill", out["noncourse_skill"])]:
        print(f"{name:16} run {r['run_id']} {r['status']:16} read {r['rows_read']:5}  +{r['inserted']} "
              f"~{r['updated']} ={r['unchanged']} -{r['invalidated']} conflicts {r['conflicts']} "
              f"warnings {r['rejected']}")
        for x in r["rejects"][:a.warnings]:
            print(f"     {x['reason']}")
    failed = any(r["status"] == "failed" for r in out["workbooks"].values())
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
