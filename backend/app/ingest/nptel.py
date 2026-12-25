"""The NPTEL open-course catalogue: courses and lectures (migration 0011, docs/DECISIONS.md D29).

    python -m backend.app.ingest.nptel load [--dry-run]     # deterministic load, no model calls
    python -m backend.app.ingest.nptel embed                # derived pass: embed new / changed text
    python -m backend.app.ingest.nptel search "moody diagram pipe friction" [--department CHE]

One JSON file, a list of courses with their lectures:

    course   -> kb.nptel_course   (key: source course_id; 9-digit NPTEL number or a playlist id, see id_kind)
    lectures -> kb.nptel_lecture  (key: course_id, lecture_number)

The source's ``skills_acquired`` list is not modelled (user decision) and goes to ``extra.skills_acquired`` without
its video links, which disagree with the lecture numbers in 712 entries; a skill's videos are its lectures' links.
Entries in ``exclude_ids`` (workshops, feedback playlists) are skipped and counted on the run, not rejected.
Instructor names in titles and descriptions are kept for now (user decision; ``pii_columns`` in the seed config).

Search is similarity: courses first, then the lectures of the best courses; code ranks. Embeddings reuse the career
map's LiteLLM embedder and model (D24); without vectors search is lexical.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel
from psycopg.types.json import Jsonb

from backend.app.seed.recommender import Run, file_hash
from recommendation_system.src.pg_store import Entity, PgStore, WriteCounts

from . import careers as CE
from .careers import Embedder, clean, text_hash

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "data" / "seed" / "nptel" / "sources.json"
PARTITION = "nptel"
S, J = "scalar", "jsonb"

COURSE = Entity("kb.nptel_course", BaseModel, "course_id", {
    "id_kind": S, "title": S, "department": S, "department_raw": S, "description": S, "prerequisites": J,
    "topics": J, "total_lectures": S, "video_hours": S, "course_url": S})
LECTURE = Entity("kb.nptel_lecture", BaseModel, "course_id,lecture_number", {
    "title": S, "video_url": S, "link_kind": S, "duration_s": S, "summary": S, "summary_quality": S,
    "key_concepts": J})
ENTITIES = (COURSE, LECTURE)

_NPTEL_ID = re.compile(r"^\d{9}$")
_PLAYLIST_ID = re.compile(r"^[A-Za-z0-9_-]{16,40}$")
_DURATION = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{2})$")
# filler the source left where a summary was not generated
_FILLER = [re.compile(r"^placeholder\b", re.I), re.compile(r"^lecture covering [^.]{0,120}\.?$", re.I)]


def id_kind(course_id: str) -> Optional[str]:
    if _NPTEL_ID.match(course_id):
        return "nptel"
    return "playlist" if _PLAYLIST_ID.match(course_id) else None


def course_url(course_id: str, kind: str) -> str:
    # a stored reference for the student to open; nothing here fetches it
    return (f"https://nptel.ac.in/courses/{course_id}" if kind == "nptel"
            else f"https://www.youtube.com/playlist?list={course_id}")


def duration_s(text: str) -> Optional[int]:
    m = _DURATION.match((text or "").strip())
    if not m:
        return None
    h, mnt, s = int(m.group(1) or 0), int(m.group(2)), int(m.group(3))
    return h * 3600 + mnt * 60 + s


def link_kind(url: str) -> str:
    u = (url or "").strip().lower()
    if not u:
        return "none"
    if "youtube.com/watch" in u or "youtu.be/" in u:
        return "video"
    if "nptel.ac.in/courses/" in u:
        return "course_page"
    return "other"


def is_filler(summary: str, repeats: int) -> bool:
    """A summary repeated across lectures of one course, or one of the source's filler phrases."""
    return repeats > 1 or any(rx.match(summary) for rx in _FILLER)


def _texts(items: Any) -> list[str]:
    return [t for t in (clean(x) for x in (items or []) if isinstance(x, str)) if t]


# ---------------------------------------------------------------- load (deterministic)
def build(path: Path, cfg: dict[str, Any]) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]],
                                                    list[str], dict[str, Any]]:
    """-> rows per table, rejects, warnings, summary (with the skipped counts)."""
    src = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(src, list):
        raise ValueError("expected a JSON list of courses")
    dept_map, excluded = cfg.get("department_map", {}), cfg.get("exclude_ids", {})
    overrides = cfg.get("overrides", {})
    rejects: list[dict[str, Any]] = []
    warnings: list[str] = []
    skipped: dict[str, int] = {}
    unmapped: dict[str, int] = {}
    courses: list[dict[str, Any]] = []
    lectures: list[dict[str, Any]] = []
    seen: set[str] = set()
    stats = {"filler_summaries": 0, "course_page_links": 0, "unreadable_durations": 0}

    for i, raw in enumerate(src, start=1):
        cid = str(raw.get("course_id", "")).strip() if isinstance(raw, dict) else ""
        if cid in excluded:
            skipped[excluded[cid]] = skipped.get(excluded[cid], 0) + 1
            continue
        r = {**raw, **{k: v for k, v in overrides.get(cid, {}).items() if not k.startswith("_")}}
        kind, title = id_kind(cid), clean(r.get("course_title", ""))
        if kind is None or not title:
            rejects.append({"row": i, "key": cid or None, "reason": f"bad course id {cid!r} or empty title"})
            continue
        if cid in seen:
            rejects.append({"row": i, "key": cid, "reason": f"duplicate course id {cid}"})
            continue
        lects = r.get("lectures") or []
        numbers = [lec.get("lecture_number") for lec in lects]
        if any(not isinstance(n, int) or n < 1 for n in numbers) or len(set(numbers)) != len(numbers):
            rejects.append({"row": i, "key": cid, "reason": "lecture numbers missing, non-positive or repeated"})
            continue
        seen.add(cid)
        dept_raw = clean(r.get("department", ""))
        dept = dept_map.get(dept_raw)
        if dept is None:
            unmapped[dept_raw] = unmapped.get(dept_raw, 0) + 1
            dept = "other"
        if r.get("total_lectures") != len(lects):
            warnings.append(f"{cid}: total_lectures {r.get('total_lectures')} but {len(lects)} lectures listed")
        try:
            hours = max(float(r.get("estimated_video_hours") or 0), 0.0)
        except (TypeError, ValueError):
            hours = 0.0
        skills = [{"skill": clean(s.get("skill", "")), "description": clean(s.get("description", "")),
                   "lectures": [n for n in s.get("relevant_lectures") or [] if n in numbers]}
                  for s in r.get("skills_acquired") or [] if isinstance(s, dict) and clean(s.get("skill", ""))]
        courses.append({"course_id": cid, "id_kind": kind, "title": title, "department": dept,
                        "department_raw": dept_raw, "description": clean(r.get("course_description", "")),
                        "prerequisites": _texts(r.get("course_prerequisites")),
                        "topics": _texts(r.get("course_level_topics")), "total_lectures": len(lects),
                        "video_hours": round(hours, 2), "course_url": course_url(cid, kind),
                        "extra": {"skills_acquired": skills}, "ord": len(courses)})

        repeats: dict[str, int] = {}
        for lec in lects:
            s = clean(lec.get("lecture_summary", ""))
            repeats[s] = repeats.get(s, 0) + 1
        for lec in sorted(lects, key=lambda x: x["lecture_number"]):
            summary, url = clean(lec.get("lecture_summary", "")), str(lec.get("video_link") or "").strip()
            filler = is_filler(summary, repeats[summary]) if summary else True
            dur = duration_s(str(lec.get("duration") or ""))
            lk = link_kind(url)
            stats["filler_summaries"] += filler
            stats["course_page_links"] += lk == "course_page"
            stats["unreadable_durations"] += dur is None
            lectures.append({"course_id": cid, "lecture_number": lec["lecture_number"],
                             "title": clean(lec.get("video_title", "")), "video_url": url, "link_kind": lk,
                             "duration_s": dur, "summary": summary,
                             "summary_quality": "placeholder" if filler else "ok",
                             "key_concepts": _texts(lec.get("key_concepts")), "extra": {}, "ord": len(lectures)})

    warnings += [f"unmapped department {d!r} ({n} courses) stored as 'other'" for d, n in sorted(unmapped.items())]
    summary = {"courses": len(courses), "lectures": len(lectures),
               "departments": len({c["department"] for c in courses}), **stats,
               "skipped": dict(sorted(skipped.items())), "rejected": len(rejects)}
    return {COURSE.table: courses, LECTURE.table: lectures}, rejects, warnings, summary


def load(store: PgStore, *, config: Path = CONFIG, repo: Path = REPO, dry_run: bool = False) -> dict[str, Any]:
    cfg = json.loads(config.read_text(encoding="utf-8"))
    path = repo / cfg["file"]
    out: dict[str, Any] = {"missing": [], "summary": {}, "run": None, "kb_rebuilt": None}
    if not path.exists():
        out["missing"].append(cfg["file"])
        return out
    run = Run(store, cfg["source_key"], cfg["file"], file_hash([path, config]), dry_run, origin="ingest")
    try:
        tables, rejects, warnings, summary = build(path, cfg)
    except Exception as e:  # noqa: BLE001  an unreadable file fails the run, recorded, not a crash
        run.rejects.append({"row": None, "key": cfg["source_key"], "reason": f"cannot read source: {e}"})
        out["run"] = run.finish(WriteCounts(), failed=str(e))
        return out
    run.rows_read = sum(len(v) for v in tables.values()) + len(rejects) + sum(summary["skipped"].values())
    run.rejects += rejects + [{"row": None, "key": cfg["source_key"], "reason": w} for w in warnings]
    counts = WriteCounts()
    c = store.conn()
    with c.transaction(force_rollback=dry_run):
        for ent in ENTITIES:
            # a rejected course must not invalidate the version already loaded
            store._upsert(c, ent, tables[ent.table], counts, origin="ingest", run_id=run.id,
                          source_type="open_resource", full=not rejects)
    out["run"] = run.finish(counts)
    c.execute("UPDATE ingest.ingest_run SET detail = detail || %s WHERE id = %s",
              (Jsonb({"skipped": summary["skipped"]}), run.id))
    out["summary"] = summary
    if counts.changed and not dry_run:
        out["kb_rebuilt"] = {"partition": PARTITION, "by_table": counts.by_table}
    return out


# ---------------------------------------------------------------- embeddings (derived)
def course_text(r: dict[str, Any]) -> str:
    topics = "; ".join(r["topics"] or [])
    return clean(f"{r['title']}. {r['description']}" + (f" Topics: {topics}" if topics else ""))


def lecture_text(r: dict[str, Any], course_title: str) -> str:
    parts = [f"{course_title}: {r['title']}."]
    if r["summary_quality"] == "ok":   # filler would make every lecture of the course look alike
        parts.append(r["summary"])
    if r["key_concepts"]:
        parts.append("Key concepts: " + ", ".join(r["key_concepts"]))
    return clean(" ".join(parts))


def lecture_owner(course_id: str, n: int) -> str:
    return f"{course_id}#{n}"


def _owners(c) -> list[tuple[str, str, str]]:
    courses = c.execute("SELECT course_id, title, description, topics FROM kb.nptel_course WHERE invalid_at IS NULL "
                        "ORDER BY ord").fetchall()
    titles = {r["course_id"]: r["title"] for r in courses}
    lects = c.execute("SELECT course_id, lecture_number, title, summary, summary_quality, key_concepts "
                      "FROM kb.nptel_lecture WHERE invalid_at IS NULL ORDER BY ord").fetchall()
    return ([("course", r["course_id"], course_text(r)) for r in courses]
            + [("lecture", lecture_owner(r["course_id"], r["lecture_number"]), lecture_text(r, titles[r["course_id"]]))
               for r in lects if r["course_id"] in titles])


def _have(c, model: str) -> dict[tuple[str, str], str]:
    return {(r["owner_kind"], r["owner_id"]): r["text_hash"] for r in c.execute(
        "SELECT owner_kind, owner_id, text_hash FROM kb.nptel_embedding WHERE model = %s", (model,))}


def embed_pending(store: PgStore, embedder: Embedder, model: str, *, batch: int = 64,
                  kinds: Optional[set[str]] = None) -> dict[str, Any]:
    """Embed every live owner whose text hash under ``model`` is missing or stale. Safe to stop and rerun."""
    c = store.conn()
    have = _have(c, model)
    owners = [o for o in _owners(c) if kinds is None or o[0] in kinds]
    todo = [o for o in owners if have.get((o[0], o[1])) != text_hash(o[2])]
    done, error = 0, None
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        try:
            vecs = embedder([o[2] for o in chunk])
        except Exception as e:  # noqa: BLE001  leave the rest pending; search falls back to lexical
            error = str(e)[:300]
            break
        with c.transaction():
            for (kind, oid, text), v in zip(chunk, vecs):
                c.execute("INSERT INTO kb.nptel_embedding (owner_kind, owner_id, model, text_hash, dims, vector) "
                          "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (owner_kind, owner_id, model) DO UPDATE SET "
                          "text_hash = EXCLUDED.text_hash, dims = EXCLUDED.dims, vector = EXCLUDED.vector, "
                          "embedded_at = now()", (kind, oid, model, text_hash(text), len(v), [float(x) for x in v]))
        done += len(chunk)
    return {"model": model, "owners": len(owners), "embedded": done, "unchanged": len(owners) - len(todo),
            "pending": len(todo) - done, "error": error}


def embedding_status(store: PgStore, model: str) -> dict[str, Any]:
    c = store.conn()
    have = _have(c, model)
    out: dict[str, Any] = {}
    for kind, oid, text in _owners(c):
        s = out.setdefault(kind, {"owners": 0, "embedded": 0})
        s["owners"] += 1
        s["embedded"] += have.get((kind, oid)) == text_hash(text)
    for s in out.values():
        s["pending"] = s["owners"] - s["embedded"]
    return out


# ---------------------------------------------------------------- similarity search
def search(store: PgStore, query: str, *, department: Optional[str] = None, embedder: Optional[Embedder] = None,
           model: Optional[str] = None, config: Path = CONFIG) -> dict[str, Any]:
    """Rank courses for free text, then the lectures of the best courses. Two stages keep a query from loading every
    lecture vector: courses are scored on their own text, lectures only within the ``lecture_pool_courses`` best.
    A course's final score is the better of its own score and its best lecture's."""
    cfg = json.loads(config.read_text(encoding="utf-8"))["search"]
    c = store.conn()
    courses = {r["course_id"]: r for r in c.execute(
        "SELECT course_id, title, department, description, topics, total_lectures, video_hours, course_url "
        "FROM kb.nptel_course WHERE invalid_at IS NULL")}
    if department:
        courses = {k: v for k, v in courses.items() if v["department"] == department}

    qv, method = None, "lexical"
    if embedder is not None and model and courses:
        cvec = {r["owner_id"]: r["vector"] for r in c.execute(
            "SELECT owner_id, vector FROM kb.nptel_embedding WHERE model = %s AND owner_kind = 'course'", (model,))
            if r["owner_id"] in courses}
        if cvec:  # no stored vectors under this model: no provider call for the query
            try:
                qv = embedder([clean(query)])[0]
            except Exception:  # noqa: BLE001
                qv = None
    if qv is not None:
        method = "embedding"
        qn = math.sqrt(sum(x * x for x in qv))
        cscore = {cid: CE._cos(v, qv, qn) for cid, v in cvec.items()}
    else:
        q = CE._tokens(query)
        cscore = {}
        for cid, r in courses.items():
            d = CE._tokens(course_text(r))
            if q and d:
                cscore[cid] = len(q & d) / len(q)   # share of the query covered: long descriptions must not win
    pool = [cid for cid, _ in sorted(cscore.items(), key=lambda x: (-x[1], x[0]))[:cfg["lecture_pool_courses"]]]

    lect_rows = c.execute("SELECT course_id, lecture_number, title, video_url, link_kind, duration_s, summary, "
                          "summary_quality, key_concepts FROM kb.nptel_lecture WHERE invalid_at IS NULL "
                          "AND course_id = ANY(%s)", (pool,)).fetchall()
    lscore: list[tuple[float, dict[str, Any]]] = []
    if method == "embedding":
        owners = [lecture_owner(r["course_id"], r["lecture_number"]) for r in lect_rows]
        lvec = {r["owner_id"]: r["vector"] for r in c.execute(
            "SELECT owner_id, vector FROM kb.nptel_embedding WHERE model = %s AND owner_kind = 'lecture' "
            "AND owner_id = ANY(%s)", (model, owners))}
        for r, oid in zip(lect_rows, owners):
            if oid in lvec:
                lscore.append((CE._cos(lvec[oid], qv, qn), r))
    else:
        q = CE._tokens(query)
        for r in lect_rows:
            d = CE._tokens(lecture_text(r, courses[r["course_id"]]["title"]))
            if q and d:
                lscore.append((len(q & d) / len(q), r))
    lscore.sort(key=lambda x: (-x[0], x[1]["course_id"], x[1]["lecture_number"]))

    def lec(score: float, r: dict[str, Any]) -> dict[str, Any]:
        return {"course_id": r["course_id"], "lecture_number": r["lecture_number"], "title": r["title"],
                "video_url": r["video_url"], "link_kind": r["link_kind"], "duration_s": r["duration_s"],
                "score": round(score, 4)}

    by_course: dict[str, list[dict[str, Any]]] = {}
    for score, r in lscore:
        if score > cfg["min_score"]:
            by_course.setdefault(r["course_id"], []).append(lec(score, r))
    ranked = []
    for cid in pool:
        best = by_course.get(cid, [])
        score = max([cscore[cid]] + [x["score"] for x in best[:1]])
        if score <= cfg["min_score"]:
            continue
        r = courses[cid]
        ranked.append({"course_id": cid, "title": r["title"], "department": r["department"],
                       "total_lectures": r["total_lectures"], "video_hours": r["video_hours"],
                       "course_url": r["course_url"], "score": round(score, 4),
                       "course_score": round(cscore[cid], 4), "lectures": best[:cfg["lectures_per_course"]]})
    ranked.sort(key=lambda x: (-x["score"], x["course_id"]))
    return {"method": method, "model": model if method == "embedding" else None,
            "courses": ranked[:cfg["top_courses"]],
            "lectures": [lec(s, r) for s, r in lscore[:cfg["top_lectures"]] if s > cfg["min_score"]]}


# ---------------------------------------------------------------- CLI
def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url
    from backend.app.db.migrate import migrate

    ap = argparse.ArgumentParser(prog="backend.app.ingest.nptel")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ld = sub.add_parser("load", help="load the catalogue (no model calls)")
    ld.add_argument("--dry-run", action="store_true")
    ld.add_argument("--warnings", type=int, default=5)
    em = sub.add_parser("embed", help="embed new or changed text through LiteLLM")
    em.add_argument("--model", default=None)
    em.add_argument("--kind", choices=["course", "lecture"], default=None, help="only this owner kind")
    se = sub.add_parser("search", help="rank courses and lectures for free text")
    se.add_argument("text")
    se.add_argument("--department", default=None)
    a = ap.parse_args(argv)

    url = database_url()
    migrate(url)
    store = PgStore(url)
    try:
        model = getattr(a, "model", None) or CE.embedding_model()
        if a.cmd == "load":
            out = load(store, dry_run=a.dry_run)
            for p in out["missing"]:
                print(f"missing source (skipped): {p}")
            r = out["run"]
            if r:
                print(f"nptel run {r['run_id']} {r['status']}{' (dry run)' if a.dry_run else ''} read "
                      f"{r['rows_read']}  +{r['inserted']} ~{r['updated']} ={r['unchanged']} -{r['invalidated']} "
                      f"conflicts {r['conflicts']} rejected {r['rejected']}")
                for x in r["rejects"][:a.warnings]:
                    print(f"     {x['key']}: {x['reason']}")
                print(json.dumps(out["summary"], indent=2))
                print(f"embeddings ({model}): {json.dumps(embedding_status(store, model))} (run `nptel embed`)")
                if not a.dry_run and r["status"] != "failed":  # chat's material search view (D110)
                    from backend.app.ingest.material_index import refresh
                    try:
                        print(f"kb.v_material refreshed: {refresh(store.conn())} lectures")
                    except Exception as e:  # noqa: BLE001  not migrated to 0034 yet
                        print(f"kb.v_material not refreshed ({type(e).__name__}); run "
                              "`python -m backend.app.ingest.material_index` after migrating")
            return 1 if r and r["status"] == "failed" else 0
        if a.cmd == "embed":
            batch = json.loads(CONFIG.read_text(encoding="utf-8"))["embedding"]["batch"]
            out = embed_pending(store, CE.litellm_embedder(model), model, batch=batch,
                                kinds={a.kind} if a.kind else None)
            print(json.dumps(out, indent=2))
            return 1 if out["error"] else 0
        out = search(store, a.text, department=a.department, embedder=CE.litellm_embedder(model, role="query"),
                     model=model)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
