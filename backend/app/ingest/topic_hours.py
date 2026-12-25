"""Backfill kb.topic.study_hours for topics loaded before the column existed (migration 0034, D112, D131).

    python -m backend.app.ingest.topic_hours load [--dry-run]          (make topic-hours[-dry])

The recommender needs every topic's study hours (data, never estimated in code). Topics ingested before migration
0034 have none, so the engine KB does not load. This run gives each such topic an even share of its course's hours:

    course hours = kb.course.credits x recommender.kb_sources.course_topic_study_hours_per_credit
    topic hours  = course hours / number of current topics of that course

A course with no credits uses ``topic_hours_default_credits``. Only topics with no hours are touched: a topic whose
hours came from a seed, a new-course ingest or an admin is left as it is. The estimate is marked in the row's
``extra.study_hours_basis`` so real figures can replace it later. Each row keeps its own ``source_type`` (the topic's
content still comes from where it came from); ``origin`` becomes ``ingest`` and ``ingest_run_id`` this run. One
ingest_run per load; running it again changes nothing; an admin-edited row is a conflict, never overwritten.
"""
from __future__ import annotations

import argparse
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

import yaml

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.models import Topic
from recommendation_system.src.pg_store import KB_ENTITIES, PgStore, WriteCounts

REPO = Path(__file__).resolve().parents[3]
THRESHOLDS = REPO / "config" / "thresholds.yaml"
PARTITION = "topic_hours"
BASIS = "credits_split"
TOPIC = next(ent for ent, _, _ in KB_ENTITIES if ent.table == "kb.topic")


def settings(path: Path = THRESHOLDS) -> dict[str, float]:
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))["recommender"]["kb_sources"]
    return {"per_credit": float(cfg["course_topic_study_hours_per_credit"]),
            "default_credits": float(cfg["topic_hours_default_credits"])}


def plan(topics: list[dict[str, Any]], credits: dict[str, Optional[float]],
         cfg: dict[str, float]) -> tuple[dict[str, float], dict[str, Any]]:
    """topic id -> hours for the topics without hours, and a summary. ``topics``: every current topic (id,
    course_code, study_hours); the split counts all of a course's topics, so a course's topics add up to its hours."""
    by_course: dict[Optional[str], list[dict[str, Any]]] = defaultdict(list)
    for t in topics:
        by_course[t["course_code"]].append(t)
    hours: dict[str, float] = {}
    no_credits, no_course = set(), []
    for code, ts in by_course.items():
        todo = [t for t in ts if t["study_hours"] is None]
        if not todo:
            continue
        if code is None:  # a topic outside any course has no credits to split: reported, left for a human
            no_course += [t["id"] for t in todo]
            continue
        cr = credits.get(code)
        if not cr:
            no_credits.add(code)
            cr = cfg["default_credits"]
        share = round(cr * cfg["per_credit"] / len(ts), 1)
        for t in todo:
            hours[t["id"]] = share
    vals = list(hours.values())
    summary = {"topics": len(topics), "to_fill": len(hours), "courses": len({t["course_code"] for t in topics
                                                                             if t["id"] in hours}),
               "courses_without_credits": sorted(no_credits), "topics_without_course": sorted(no_course),
               "hours_per_credit": cfg["per_credit"]}
    if vals:
        summary["distribution"] = {"min": min(vals), "max": max(vals), "mean": round(statistics.fmean(vals), 2),
                                   "median": statistics.median(vals),
                                   "p10": round(statistics.quantiles(vals, n=10)[0], 1) if len(vals) > 1 else vals[0],
                                   "p90": round(statistics.quantiles(vals, n=10)[-1], 1) if len(vals) > 1 else vals[0]}
    return hours, summary


def load(store: PgStore, *, config: Path = THRESHOLDS, dry_run: bool = False) -> dict[str, Any]:
    """Returns {run, summary, kb_rebuilt}."""
    cfg = settings(config)
    c = store.conn()
    rows = c.execute("SELECT * FROM kb.topic WHERE invalid_at IS NULL").fetchall()
    credits = {r["code"]: r["credits"] for r in c.execute("SELECT code, credits FROM kb.course WHERE invalid_at IS NULL")}
    hours, summary = plan([{"id": r["id"], "course_code": r["course_code"], "study_hours": r["study_hours"]}
                           for r in rows], credits, cfg)
    rel = config.relative_to(REPO).as_posix()
    run = Run(store, PARTITION, rel, file_hash([config]), dry_run, origin="ingest")
    run.rows_read = len(rows)
    by_source: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        h = hours.get(r["id"])
        if h is None:
            continue
        row = {TOPIC.key: r[TOPIC.key], **{f: store._norm(TOPIC, f, r[f]) for f in TOPIC.columns}}
        row["study_hours"] = h
        row["extra"] = {**(r["extra"] or {}), "study_hours_basis": BASIS}
        row["ord"] = r["ord"]
        try:  # the same validation as any ingest (CLAUDE.md 9.3)
            TOPIC.from_row(row)
        except Exception as e:  # noqa: BLE001
            run.rejects.append({"row": None, "key": r["id"], "reason": str(e).splitlines()[0]})
            continue
        by_source[r["source_type"] or "institute"].append(row)
    counts = WriteCounts()
    with c.transaction(force_rollback=dry_run):
        for source_type, group in sorted(by_source.items()):
            store._upsert(c, TOPIC, group, counts, origin="ingest", run_id=run.id, source_type=source_type,
                          full=False)
    store._derived, store._kb_cache = None, None
    out = {"run": run.finish(counts), "summary": summary, "kb_rebuilt": None}
    if counts.changed and not dry_run:  # one change event per run, never one per row (CLAUDE.md 9.2)
        out["kb_rebuilt"] = {"type": "kb.rebuilt", "partition": PARTITION, "run_id": run.id,
                             "by_table": counts.by_table}
    return out


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.ingest.topic_hours")
    ap.add_argument("cmd", choices=["load"])
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    store = PgStore(database_url())
    try:
        out = load(store, dry_run=a.dry_run)
    finally:
        store.close()
    r, s = out["run"], out["summary"]
    print(f"topic hours: ~{r['updated']} ={r['unchanged']} conflicts {r['conflicts']} rejected {r['rejected']} "
          f"({r['status']}{', dry run' if a.dry_run else ''})")
    print(f"  {s['to_fill']} of {s['topics']} topics filled across {s['courses']} courses, "
          f"{s['hours_per_credit']:g} h per credit")
    if "distribution" in s:
        d = s["distribution"]
        print(f"  hours per topic: min {d['min']} p10 {d['p10']} median {d['median']} mean {d['mean']} "
              f"p90 {d['p90']} max {d['max']}")
    if s["courses_without_credits"]:
        print(f"  {len(s['courses_without_credits'])} courses without credits used the default: "
              + ", ".join(s["courses_without_credits"]))
    if s["topics_without_course"]:
        print(f"  {len(s['topics_without_course'])} topics outside any course left empty")
    for x in r["rejects"]:
        print(f"  reject {x['key']}: {x['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
