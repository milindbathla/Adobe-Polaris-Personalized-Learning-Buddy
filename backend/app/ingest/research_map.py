"""The faculty research interest map (migration 0008, docs/DECISIONS.md D26).

    python -m backend.app.ingest.research_map load [--dry-run]   # deterministic load, no model calls
    python -m backend.app.ingest.research_map embed              # derived pass: embed new / changed text
    python -m backend.app.ingest.research_map search "battery materials" [--unit CHE]

Three sheets of one workbook:

    Department Coverage -> kb.academic_unit    (27 units; the source's counts kept in extra.source_counts)
    Faculty Directory   -> kb.faculty          (faculty kept after the config exclusions)
    Interest Map        -> kb.faculty_interest (one row per kept faculty and interest label; theme per row)

Faculty whose appointment is listed in ``exclude_appointments`` (visiting, emeritus, on leave, unverified, former),
and those without research topics, are skipped on purpose: counted as ``skipped`` on the ingest run, not rejected.
Their interest rows are skipped with them. Source wording for appointment, contact guidance and evidence maps to a
stored slug; an unknown value rejects the row, so a changed source cannot slip through.

Keys carry no institute name: the source id "<prefix>-0001" becomes "fac_0001"; an interest's key is the slug of its
label, shared across faculty. Personal data is stored for now (user decision) and listed in the seed config's
``pii_columns`` for masking later.

Search is similarity on the interest labels and each faculty member's topic text, grouped by faculty; code ranks.
Embeddings reuse the career map's LiteLLM embedder and model (D24); without vectors search is lexical.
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
from .careers import Embedder, clean, slug, text_hash
from .xlsx import read_workbook

REPO = Path(__file__).resolve().parents[3]
CONFIG = REPO / "data" / "seed" / "research_map" / "sources.json"
PARTITION = "research_map"
S, J = "scalar", "jsonb"

UNIT = Entity("kb.academic_unit", BaseModel, "unit_code", {"name": S, "grouping": S, "research_areas": J,
                                                          "roster_url": S, "research_page_url": S})
FACULTY = Entity("kb.faculty", BaseModel, "faculty_id", {
    "name": S, "other_names": S, "unit_code": S, "also_listed": J, "title": S, "appointment": S,
    "contact_guidance": S, "research_evidence": S, "research_topics": J, "research_text": S, "email": S,
    "profile_url": S, "research_source_url": S, "roster_url": S})
INTEREST = Entity("kb.faculty_interest", BaseModel, "faculty_id,interest_key", {
    "label": S, "research_match": S, "theme": S, "evidence_type": S, "research_source_url": S})
ENTITIES = (UNIT, FACULTY, INTEREST)

# source wording -> stored value (the slugs never carry the institute's name)
APPOINTMENT = {"Regular / joint": "regular_joint", "Adjunct": "adjunct", "Professor of Practice": "professor_of_practice",
               "Research faculty": "research_faculty", "Visiting": "visiting", "Emeritus": "emeritus",
               "On leave": "on_leave", "Appointment to verify": "to_verify", "Former / check": "former_check"}
GUIDANCE = {"Shortlist for project fit": "shortlist",
            "Confirm current appointment and supervision": "confirm_appointment",
            "Research topics to verify": "verify_topics", "Confirm project mentoring": "confirm_mentoring"}
GUIDANCE_PATTERNS = [(re.compile(r"^check current .* affiliation$", re.I), "check_affiliation")]
RESEARCH_EVIDENCE = {"Published interests": "published", "Research interests unavailable": "unavailable",
                     "Named research group": "research_group", "Publication-derived": "publication_derived",
                     "Other public research profile": "other_profile"}
EVIDENCE_TYPE = {"Faculty profile": "faculty_profile", "Department roster": "department_roster",
                 "Institutional research profile": "institutional_profile",
                 "Faculty research site": "research_site", "Research profile": "research_profile",
                 "Department research group": "department_group", "Publication-derived": "publication_derived",
                 "Faculty research statement": "research_statement"}
_ID = re.compile(r"^[A-Za-z]+-(\d+)$")
_TOPIC_SEP = re.compile(r"\s*[·|]\s*")
SOURCE_COUNTS = {"Primary faculty": "primary_faculty", "Listed affiliations": "listed_affiliations",
                 "Affiliations with research": "affiliations_with_research", "Research gaps": "research_gaps",
                 "Central directory cards": "directory_cards", "Cards captured": "cards_captured"}


def _guidance(v: str) -> Optional[str]:
    if v in GUIDANCE:
        return GUIDANCE[v]
    return next((slug_ for rx, slug_ in GUIDANCE_PATTERNS if rx.match(v)), None)


def _col(rec: dict[str, str], *prefixes: str) -> str:
    """A cell by header prefix, for headers that carry the institute's name ("Public <name> email")."""
    for k, v in rec.items():
        if any(k.lower().startswith(p.lower()) for p in prefixes):
            return v
    return ""


def _email_col(rec: dict[str, str]) -> str:
    return next((v for k, v in rec.items() if k.lower().startswith("public") and k.lower().endswith("email")), "")


def _codes(cell: str) -> list[str]:
    return [c.strip() for c in (cell or "").split(",") if c.strip()]


def topics(cell: str) -> list[str]:
    return [t for t in (clean(x) for x in _TOPIC_SEP.split(cell or "")) if t]


def faculty_key(source_id: str) -> Optional[str]:
    m = _ID.match((source_id or "").strip())
    return f"fac_{m.group(1)}" if m else None


# ---------------------------------------------------------------- load (deterministic)
def build(path: Path, cfg: dict[str, Any]) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]],
                                                    list[str], dict[str, Any]]:
    """-> rows per table, rejects, warnings, summary (with the skipped counts)."""
    wb = read_workbook(path, only=lambda n: n in {"Faculty Directory", "Interest Map", "Department Coverage"})
    rejects: list[dict[str, Any]] = []
    skipped: dict[str, int] = {}

    def reject(sheet: str, r: dict[str, str], why: str) -> None:
        rejects.append({"row": int(r["_row"]), "key": sheet, "reason": why})

    def skip(why: str) -> None:
        skipped[why] = skipped.get(why, 0) + 1

    units = []
    for r in wb["Department Coverage"].table("Academic unit"):
        code = r.get("Code", "").strip()
        if not code or not r.get("Academic unit", "").strip():
            reject("Department Coverage", r, "empty unit code or name")
            continue
        counts = {}
        for src, k in SOURCE_COUNTS.items():
            try:
                counts[k] = int(r.get(src, "") or 0)
            except ValueError:
                counts[k] = None
        units.append({"unit_code": code, "name": clean(r["Academic unit"]),
                      "grouping": clean(next((v for k, v in r.items() if k.lower().endswith("grouping")), "")),
                      "research_areas": [a for a in (clean(x) for x in _col(r, "Selected").split(",")) if a],
                      "roster_url": r.get("Department roster", "").strip(),
                      "research_page_url": next((v.strip() for k, v in r.items() if k.endswith("research page")), ""),
                      "extra": {"source_counts": counts}, "ord": len(units)})
    unit_codes = {u["unit_code"] for u in units}

    excluded = set(cfg.get("exclude_appointments", []))
    faculty, kept_src, skipped_src, seen_ids = [], {}, set(), set()
    for r in wb["Faculty Directory"].table("Professor"):
        fid = faculty_key(r.get("Faculty ID", ""))
        appt_src = r.get("Appointment status", "").strip()
        appt, guide = APPOINTMENT.get(appt_src), _guidance(r.get("Project contact guidance", "").strip())
        evid = RESEARCH_EVIDENCE.get(r.get("Research evidence", "").strip())
        if fid is None or not r.get("Professor", "").strip():
            reject("Faculty Directory", r, f"bad faculty id {r.get('Faculty ID')!r} or empty name")
            continue
        if appt is None or guide is None or evid is None:
            reject("Faculty Directory", r, f"unknown appointment {appt_src!r}, guidance "
                                           f"{r.get('Project contact guidance')!r} or evidence {r.get('Research evidence')!r}")
            continue
        if fid in seen_ids:
            reject("Faculty Directory", r, f"duplicate faculty id {fid}")
            continue
        seen_ids.add(fid)
        tps = topics(r.get("Research interests", ""))
        if appt_src in excluded:
            skip(f"appointment: {appt_src}")
            skipped_src.add(r["Faculty ID"].strip())
            continue
        if cfg.get("exclude_without_research", True) and not tps:
            skip("no research topics")
            skipped_src.add(r["Faculty ID"].strip())
            continue
        kept_src[r["Faculty ID"].strip()] = fid
        faculty.append({"faculty_id": fid, "name": clean(r["Professor"]),
                        "other_names": clean(r.get("Other published names", "")),
                        "unit_code": r.get("Unit code", "").strip(),
                        "also_listed": _codes(r.get("Also listed in (codes)", "")),
                        "title": clean(r.get("Faculty title", "")), "appointment": appt, "contact_guidance": guide,
                        "research_evidence": evid, "research_topics": tps,
                        "research_text": clean(r.get("Research interests", "")), "email": _email_col(r).strip(),
                        "profile_url": r.get("Faculty profile", "").strip(),
                        "research_source_url": r.get("Research source", "").strip(),
                        "roster_url": r.get("Roster source", "").strip(), "extra": {}, "ord": len(faculty)})

    interests, seen = [], set()
    for r in wb["Interest Map"].table("Student interest"):
        src = r.get("Faculty ID", "").strip()
        if src in skipped_src:
            skip("interest of a skipped faculty member")
            continue
        fid, label = kept_src.get(src), clean(r.get("Student interest", ""))
        ev = EVIDENCE_TYPE.get(r.get("Evidence type", "").strip())
        if fid is None or not label or ev is None:
            reject("Interest Map", r, f"unknown faculty {src!r}, empty label or unknown evidence "
                                      f"{r.get('Evidence type')!r}")
            continue
        key = slug(label)
        if (fid, key) in seen:
            reject("Interest Map", r, f"duplicate interest {key!r} for {fid}")
            continue
        seen.add((fid, key))
        interests.append({"faculty_id": fid, "interest_key": key, "label": label,
                          "research_match": clean(r.get("Research match", "")),
                          "theme": clean(r.get("Research theme", "")), "evidence_type": ev,
                          "research_source_url": r.get("Research source", "").strip(), "extra": {},
                          "ord": len(interests)})

    codes = {f["unit_code"] for f in faculty} | {c for f in faculty for c in f["also_listed"]}
    warnings = [f"pending_reference: unit {c} is not in the coverage sheet" for c in sorted(codes - unit_codes)]
    summary = {"units": len(units), "faculty": len(faculty), "interests": len(interests),
               "interest_labels": len({i["interest_key"] for i in interests}),
               "skipped": dict(sorted(skipped.items())), "rejected": len(rejects), "pending_units": len(warnings)}
    return {UNIT.table: units, FACULTY.table: faculty, INTEREST.table: interests}, rejects, warnings, summary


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
        run.rejects.append({"row": None, "key": cfg["source_key"], "reason": f"cannot read workbook: {e}"})
        out["run"] = run.finish(WriteCounts(), failed=str(e))
        return out
    run.rows_read = sum(len(v) for v in tables.values()) + len(rejects) + sum(summary["skipped"].values())
    run.rejects += rejects + [{"row": None, "key": cfg["source_key"], "reason": w} for w in warnings]
    counts = WriteCounts()
    c = store.conn()
    with c.transaction(force_rollback=dry_run):
        for ent in ENTITIES:
            rows = tables[ent.table]
            for r in rows:
                r.setdefault("extra", {})
            # a rejected row must not invalidate the version already loaded
            store._upsert(c, ent, rows, counts, origin="ingest", run_id=run.id, source_type="institute",
                          full=not rejects)
    out["run"] = run.finish(counts)
    # skipped rows are deliberate, not rejects; the source's check date is per run (a per-row stamp would version
    # every row on each load)
    c.execute("UPDATE ingest.ingest_run SET detail = detail || %s WHERE id = %s",
              (Jsonb({"skipped": summary["skipped"], "as_of": cfg.get("as_of")}), run.id))
    out["summary"] = summary
    if counts.changed and not dry_run:
        out["kb_rebuilt"] = {"partition": PARTITION, "by_table": counts.by_table}
    return out


# ---------------------------------------------------------------- embeddings (derived)
def _owners(c) -> list[tuple[str, str, str]]:
    labels = c.execute("SELECT DISTINCT ON (interest_key) interest_key, label FROM kb.faculty_interest "
                       "WHERE invalid_at IS NULL ORDER BY interest_key, ord").fetchall()
    fac = c.execute("SELECT faculty_id, research_text FROM kb.faculty WHERE invalid_at IS NULL ORDER BY ord").fetchall()
    return ([("interest", r["interest_key"], r["label"]) for r in labels]
            + [("faculty", r["faculty_id"], r["research_text"]) for r in fac if r["research_text"]])


def embed_pending(store: PgStore, embedder: Embedder, model: str, *, batch: int = 50) -> dict[str, Any]:
    """Embed every live owner whose text hash under ``model`` is missing or stale. Safe to stop and rerun."""
    c = store.conn()
    have = {(r["owner_kind"], r["owner_id"]): r["text_hash"] for r in c.execute(
        "SELECT owner_kind, owner_id, text_hash FROM kb.faculty_embedding WHERE model = %s", (model,))}
    owners = _owners(c)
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
                c.execute("INSERT INTO kb.faculty_embedding (owner_kind, owner_id, model, text_hash, dims, vector) "
                          "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (owner_kind, owner_id, model) DO UPDATE SET "
                          "text_hash = EXCLUDED.text_hash, dims = EXCLUDED.dims, vector = EXCLUDED.vector, "
                          "embedded_at = now()", (kind, oid, model, text_hash(text), len(v), [float(x) for x in v]))
        done += len(chunk)
    return {"model": model, "owners": len(owners), "embedded": done, "unchanged": len(owners) - len(todo),
            "pending": len(todo) - done, "error": error}


def embedding_status(store: PgStore, model: str) -> dict[str, int]:
    c = store.conn()
    have = {(r["owner_kind"], r["owner_id"]): r["text_hash"] for r in c.execute(
        "SELECT owner_kind, owner_id, text_hash FROM kb.faculty_embedding WHERE model = %s", (model,))}
    owners = _owners(c)
    fresh = sum(have.get((o[0], o[1])) == text_hash(o[2]) for o in owners)
    return {"owners": len(owners), "embedded": fresh, "pending": len(owners) - fresh}


# ---------------------------------------------------------------- similarity search
def search(store: PgStore, query: str, *, unit: Optional[str] = None, embedder: Optional[Embedder] = None,
           model: Optional[str] = None, config: Path = CONFIG) -> dict[str, Any]:
    """Rank faculty for free text. An interest label's score goes to every faculty member holding it; a faculty
    member's own topic text scores too. Best score plus a small bonus per extra matched label. ``unit`` keeps
    faculty whose home unit or a second listing is that code (cross-department programmes have no home members)."""
    cfg = json.loads(config.read_text(encoding="utf-8"))["search"]
    c = store.conn()
    fac = {r["faculty_id"]: r for r in c.execute(
        "SELECT faculty_id, name, unit_code, also_listed, title, appointment, contact_guidance, email, profile_url, "
        "research_text FROM kb.faculty WHERE invalid_at IS NULL")}
    if unit:
        fac = {k: v for k, v in fac.items() if v["unit_code"] == unit or unit in (v["also_listed"] or [])}
    holders: dict[str, list[dict[str, Any]]] = {}
    labels: dict[str, str] = {}
    for r in c.execute("SELECT faculty_id, interest_key, label, theme, research_match FROM kb.faculty_interest "
                       "WHERE invalid_at IS NULL"):
        if r["faculty_id"] in fac:
            holders.setdefault(r["interest_key"], []).append(r)
            labels.setdefault(r["interest_key"], r["label"])

    scored: list[tuple[float, str, str]] = []     # (score, owner_kind, owner_id)
    method = "lexical"
    vecs: dict[tuple[str, str], list[float]] = {}
    if embedder is not None and model:
        vecs = {(r["owner_kind"], r["owner_id"]): r["vector"] for r in c.execute(
            "SELECT owner_kind, owner_id, vector FROM kb.faculty_embedding WHERE model = %s", (model,))}
    qv = None
    if vecs:  # no stored vectors under this model: no provider call for the query
        try:
            qv = embedder([clean(query)])[0]
        except Exception:  # noqa: BLE001
            qv = None
    if qv is not None:
        method = "embedding"
        scored = [(CE._cos(v, qv, math.sqrt(sum(x * x for x in v))), kind, oid) for (kind, oid), v in vecs.items()
                  if (kind == "interest" and oid in holders) or (kind == "faculty" and oid in fac)]
    else:
        q = CE._tokens(query)
        for key, label in labels.items():
            d = CE._tokens(label)
            if q and d:
                scored.append((len(q & d) / math.sqrt(len(q) * len(d)), "interest", key))
        for fid, f in fac.items():
            d = CE._tokens(f["research_text"])
            if q and d:
                # long topic lists would win on raw overlap: score on the share of the query they cover
                scored.append((0.8 * len(q & d) / len(q), "faculty", fid))
    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    top = [x for x in scored[:cfg["top_matches"]] if x[0] > cfg["min_score"]]

    agg: dict[str, dict[str, Any]] = {}
    for score, kind, oid in top:
        if kind == "interest":
            for h in holders.get(oid, []):
                a = agg.setdefault(h["faculty_id"], {"best": score, "matches": []})
                a["best"] = max(a["best"], score)
                a["matches"].append({"interest": h["label"], "theme": h["theme"], "research_match": h["research_match"],
                                     "score": round(score, 4)})
        else:
            a = agg.setdefault(oid, {"best": score, "matches": []})
            a["best"] = max(a["best"], score)
            a["matches"].append({"interest": None, "theme": None, "research_match": "research topics",
                                 "score": round(score, 4)})
    ranked = []
    for fid, a in agg.items():
        f = fac[fid]
        n_labels = sum(m["interest"] is not None for m in a["matches"])
        bonus = cfg["extra_hit_bonus"] * min(max(n_labels - 1, 0), cfg["max_bonus_hits"])
        ranked.append({"faculty_id": fid, "name": f["name"], "unit_code": f["unit_code"], "title": f["title"],
                       "appointment": f["appointment"], "contact_guidance": f["contact_guidance"],
                       "email": f["email"], "profile_url": f["profile_url"], "score": round(a["best"] + bonus, 4),
                       "matches": a["matches"]})
    ranked.sort(key=lambda r: (-r["score"], r["faculty_id"]))
    return {"method": method, "model": model if method == "embedding" else None,
            "faculty": ranked[:cfg["top_faculty"]]}


# ---------------------------------------------------------------- CLI
def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url
    from backend.app.db.migrate import migrate

    ap = argparse.ArgumentParser(prog="backend.app.ingest.research_map")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ld = sub.add_parser("load", help="load the workbook (no model calls)")
    ld.add_argument("--dry-run", action="store_true")
    ld.add_argument("--warnings", type=int, default=5)
    em = sub.add_parser("embed", help="embed new or changed text through LiteLLM")
    em.add_argument("--model", default=None)
    se = sub.add_parser("search", help="rank faculty for free text")
    se.add_argument("text")
    se.add_argument("--unit", default=None)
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
                print(f"research map run {r['run_id']} {r['status']}{' (dry run)' if a.dry_run else ''} read "
                      f"{r['rows_read']}  +{r['inserted']} ~{r['updated']} ={r['unchanged']} -{r['invalidated']} "
                      f"conflicts {r['conflicts']} rejected {r['rejected']}")
                for x in r["rejects"][:a.warnings]:
                    print(f"     {x['key']}: {x['reason']}")
                print(json.dumps(out["summary"], indent=2))
                st = embedding_status(store, model)
                print(f"embeddings ({model}): {st['embedded']}/{st['owners']} fresh, {st['pending']} pending "
                      "(run `research_map embed`)")
            return 1 if r and r["status"] == "failed" else 0
        if a.cmd == "embed":
            batch = json.loads(CONFIG.read_text(encoding="utf-8"))["embedding"]["batch"]
            out = embed_pending(store, CE.litellm_embedder(model), model, batch=batch)
            print(json.dumps(out, indent=2))
            return 1 if out["error"] else 0
        out = search(store, a.text, unit=a.unit, embedder=CE.litellm_embedder(model, role="query"), model=model)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
