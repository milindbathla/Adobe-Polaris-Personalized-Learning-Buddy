"""CLI: python -m recommendation_system <student_id> [--event initial] [--now ISO] [--data DIR] [--dry-run]"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
import os

from .src.replan import EVENT_STAGES, ReplanOrchestrator
from .src.storage import DEFAULT_KB_ROOT, DEFAULT_STUDENTS_DIR, JSONStore


def main() -> None:
    import backend.app.db.database  # noqa: F401  (ensures .env is loaded)
    ap = argparse.ArgumentParser(prog="recommendation_system")
    ap.add_argument("student_id")
    ap.add_argument("--event", default="initial", choices=sorted(EVENT_STAGES))
    ap.add_argument("--now", default=None, help="ISO datetime, e.g. 2027-02-15T08:00:00+05:30")
    ap.add_argument("--data", default=None, help="KB root (contains kb/); omit to use DATABASE_URL when set")
    ap.add_argument("--students", default=None,
                    help="per-student JSON folder (default: data/student_state/samples/recommendation, "
                         "or <data>/students when --data is given)")
    ap.add_argument("--dry-run", action="store_true", help="do not write plans.json / calendar.json")
    args = ap.parse_args()

    now = datetime.fromisoformat(args.now) if args.now else datetime.now().astimezone()
    if args.data is None and args.students is None and os.getenv("DATABASE_URL"):
        from .src.pg_store import PgStore
        store = PgStore(os.environ["DATABASE_URL"])
    else:
        data_root = args.data or str(DEFAULT_KB_ROOT)
        students = args.students or (None if data_root != str(DEFAULT_KB_ROOT) else str(DEFAULT_STUDENTS_DIR))
        store = JSONStore(data_root, students)
    orch = ReplanOrchestrator(store)
    res = orch.handle(args.student_id, args.event, now, commit=not args.dry_run)
    print(json.dumps({
        "event": res.event, "stages_run": res.stages_run, "committed": res.committed,
        "validation": [{"code": i.code, "message": i.message} for i in res.validation.issues],
        "plan": res.plan.model_dump(mode="json"),
        "diff": res.diff.model_dump(mode="json"),
    }, indent=2))


if __name__ == "__main__":
    main()
