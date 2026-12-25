"""Seed loader for the engine KB and the recommender's student state (CLAUDE.md 9.2).

    python -m backend.app.seed.recommender                  # KB + the six Data Source 1 seed students
    python -m backend.app.seed.recommender --dry-run        # counts only, nothing written
    python -m backend.app.seed.recommender --students-dir data/student_state/samples/recommendation

Every load is an ``ingest.ingest_run`` row (source, file hash, counts per table, rejects). Upserts are by natural
key, so loading the same files twice changes nothing; a row an admin edited is left alone and counted as a
conflict. Students come from the Data Source 1 seeds (data/student_state/seed/students) turned into engine state
by seed_to_engines.build, at a fixed clock and with the persona overlays the gateway tests use, unless an
engine-format directory is given with --students-dir.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from psycopg.types.json import Jsonb

from recommendation_system.src.models import Goals, Mastery, PlansFile, Preferences, Profile
from recommendation_system.src.pg_store import PgStore, WriteCounts
from recommendation_system.src.storage import DEFAULT_KB_ROOT, JSONStore, StudentState

REPO = Path(__file__).resolve().parents[3]
SEED_STUDENTS = REPO / "data" / "student_state" / "seed" / "students"
OVERLAYS = REPO / "testing" / "gateway_e2e" / "personas.json"
SEED_NOW = "2027-02-15T08:00:00+05:30"  # the clock the seeds are built for (Monday of 2027-W07)


def file_hash(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(p.relative_to(REPO).as_posix().encode() if p.is_relative_to(REPO) else p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()


class Run:
    """One ingest_run row."""

    def __init__(self, store: PgStore, entity: str, source: str, digest: str, dry_run: bool, origin: str = "seed"):
        self.store, self.dry_run = store, dry_run
        self.id = store.conn().execute(
            "INSERT INTO ingest.ingest_run (entity, source_path, file_hash, origin, dry_run) VALUES (%s, %s, %s, %s, %s)"
            " RETURNING id", (entity, source, digest, origin, dry_run)).fetchone()["id"]
        self.rejects: list[dict[str, Any]] = []
        self.rows_read = 0

    def finish(self, counts: WriteCounts, failed: Optional[str] = None) -> dict[str, Any]:
        status = "failed" if failed else ("done_with_issues" if self.rejects or counts.conflicts else "done")
        self.store.conn().execute(
            "UPDATE ingest.ingest_run SET status = %s, finished_at = now(), rows_read = %s, inserted = %s, "
            "updated = %s, unchanged = %s, invalidated = %s, conflicts = %s, rejected = %s, rejects = %s, "
            "detail = %s WHERE id = %s",
            (status, self.rows_read, counts.inserted, counts.updated, counts.unchanged, counts.invalidated,
             counts.conflicts, len(self.rejects), Jsonb(self.rejects),
             Jsonb({"by_table": counts.by_table, **({"error": failed} if failed else {})}), self.id))
        return {"run_id": self.id, "status": status, "rows_read": self.rows_read, "inserted": counts.inserted,
                "updated": counts.updated, "unchanged": counts.unchanged, "invalidated": counts.invalidated,
                "conflicts": counts.conflicts, "rejected": len(self.rejects), "rejects": self.rejects}


def load_kb(store: PgStore, kb_root: Path = DEFAULT_KB_ROOT, dry_run: bool = False) -> dict[str, Any]:
    files = sorted((kb_root / "kb").glob("*.json"))
    run = Run(store, "kb", str(_rel(kb_root / "kb")), file_hash(files), dry_run)
    try:
        kb = JSONStore(kb_root).load_kb()
    except Exception as e:  # noqa: BLE001  a bad file fails the run, recorded, not a crash
        run.rejects.append({"row": None, "key": None, "reason": f"cannot read KB: {e}"})
        return run.finish(WriteCounts(), failed=str(e))
    run.rows_read = (len(kb.structure.courses) + len(kb.competency.skills) + len(kb.competency.topics)
                     + len(kb.competency.goal_profiles) + len(kb.content.resources) + len(kb.content.practice_items)
                     + len(kb.content.assessments) + len(kb.content.opportunities) + 1
                     + len(kb.rules.model_dump()))
    counts = store.write_kb(kb, origin="seed", run_id=run.id, dry_run=dry_run)
    return run.finish(counts)


def _seed_states(seeds_dir: Path, now: str, overlays_path: Optional[Path]) -> tuple[list[tuple[str, Any]], list[Path]]:
    sys.path.insert(0, str(REPO / "data" / "student_state"))
    from seed_to_engines import build  # noqa: E402

    overlays = json.loads(overlays_path.read_text()) if overlays_path and overlays_path.exists() else {}
    clock = datetime.fromisoformat(now)
    out, files = [], sorted(seeds_dir.glob("S*.json"))
    for f in files:
        try:
            out.append((f.stem, build(json.loads(f.read_text()), clock, overlays.get(f.stem))["recommendation"]))
        except Exception as e:  # noqa: BLE001
            out.append((f.stem, e))
    return out, files + ([overlays_path] if overlays_path and overlays_path.exists() else [])


def _state(files: dict[str, Any]) -> StudentState:
    sid = files["profile.json"]["student_id"]
    base = {"student_id": sid}
    return StudentState(profile=Profile.model_validate(files["profile.json"]),
                        goals=Goals.model_validate(files.get("goals.json", base)),
                        mastery=Mastery.model_validate(files.get("mastery.json", base)),
                        preferences=Preferences.model_validate(files.get("preferences.json", base)),
                        plans=PlansFile.model_validate(files.get("plans.json", base)),
                        calendar=None)  # the calendar belongs to the Calendar Object (D36)


def load_students(store: PgStore, *, students_dir: Optional[Path] = None, seeds_dir: Path = SEED_STUDENTS,
                  now: str = SEED_NOW, overlays: Optional[Path] = OVERLAYS, dry_run: bool = False) -> dict[str, Any]:
    if students_dir is not None:
        files = sorted(students_dir.glob("*/*.json"))
        js = JSONStore(students_dir.parent, students_dir)
        states: list[tuple[str, Any]] = []
        for sid in js.list_students():
            try:
                states.append((sid, js.load_inputs(sid)))
            except Exception as e:  # noqa: BLE001
                states.append((sid, e))
        source = str(_rel(students_dir))
    else:
        raw, files = _seed_states(seeds_dir, now, overlays)
        states = []
        for sid, x in raw:
            try:
                states.append((sid, x if isinstance(x, Exception) else _state(x)))
            except Exception as e:  # noqa: BLE001
                states.append((sid, e))
        source = str(_rel(seeds_dir))
    run = Run(store, "student", source, file_hash(files), dry_run)
    counts = WriteCounts()
    c = store.conn()
    with c.transaction(force_rollback=dry_run):
        for i, (sid, st) in enumerate(states):
            run.rows_read += 1
            if isinstance(st, Exception):
                run.rejects.append({"row": i, "key": sid, "reason": str(st)})
                continue
            got = store.write_student(st, origin="seed", run_id=run.id)
            for t, d in got.by_table.items():
                for what, n in d.items():
                    if n:
                        counts.add(t, what, n)
    return run.finish(counts)


def _rel(p: Path) -> Path:
    try:
        return p.resolve().relative_to(REPO)
    except ValueError:
        return p


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url
    from backend.app.db.migrate import migrate

    ap = argparse.ArgumentParser(prog="backend.app.seed.recommender")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--kb-root", default=str(DEFAULT_KB_ROOT))
    ap.add_argument("--students-dir", help="engine-format student folders instead of the Data Source 1 seeds")
    ap.add_argument("--now", default=SEED_NOW)
    a = ap.parse_args(argv)
    url = database_url()
    migrate(url)
    store = PgStore(url)
    try:
        kb = load_kb(store, Path(a.kb_root), dry_run=a.dry_run)
        st = load_students(store, students_dir=Path(a.students_dir) if a.students_dir else None, now=a.now,
                           dry_run=a.dry_run)
    finally:
        store.close()
    for name, r in (("kb", kb), ("students", st)):
        print(f"{name}: run {r['run_id']} {r['status']}  read {r['rows_read']}  +{r['inserted']} ~{r['updated']} "
              f"={r['unchanged']} -{r['invalidated']} conflicts {r['conflicts']} rejected {r['rejected']}")
        for x in r["rejects"]:
            print(f"   rejected {x['key']}: {x['reason']}")
    return 0 if kb["status"] != "failed" and st["status"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
