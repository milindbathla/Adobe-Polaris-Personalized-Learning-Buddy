"""Apply the SQL migrations in backend/migrations in order, once each.

    python -m backend.app.db.migrate                 # uses DATABASE_URL (or the local dev server)
    python -m backend.app.db.migrate --status

Each file runs in its own transaction and is recorded in public.schema_migrations with its hash. A file that
changed after it was applied is an error: migrations are additive, so write a new one instead.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import psycopg

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"


def _files() -> list[Path]:
    return sorted(p for p in MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql"))


def _lf(p: Path) -> bytes:
    return p.read_bytes().replace(b"\r\n", b"\n")


def _hash(p: Path) -> str:
    return hashlib.sha256(_lf(p)).hexdigest()


def _unchanged(p: Path, recorded: str) -> bool:
    """A Windows checkout rewrites line endings, so a database migrated there records the CRLF bytes (D63 dumps
    move between machines). Both forms are the same migration; any other difference is a real edit."""
    crlf = _lf(p).replace(b"\n", b"\r\n")
    return recorded in (_hash(p), hashlib.sha256(crlf).hexdigest())


def migrate(conninfo: str) -> list[str]:
    """Apply pending migrations; returns the versions applied now."""
    applied_now = []
    with psycopg.connect(conninfo, autocommit=True) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS public.schema_migrations (version text PRIMARY KEY, "
                     "sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())")
        done = dict(conn.execute("SELECT version, sha256 FROM public.schema_migrations").fetchall())
        for p in _files():
            v = p.stem
            if v in done:
                if not _unchanged(p, done[v]):
                    raise RuntimeError(f"migration {v} changed after it was applied; add a new migration instead")
                continue
            with conn.transaction():
                conn.execute(p.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO public.schema_migrations (version, sha256) VALUES (%s, %s)",
                             (v, _hash(p)))
            applied_now.append(v)
    return applied_now


def status(conninfo: str) -> list[tuple[str, bool]]:
    with psycopg.connect(conninfo, autocommit=True) as conn:
        exists = conn.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL").fetchone()[0]
        done = {r[0] for r in conn.execute("SELECT version FROM public.schema_migrations")} if exists else set()
    return [(p.stem, p.stem in done) for p in _files()]


def main(argv: list[str] | None = None) -> int:
    from .database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.db.migrate")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args(argv)
    url = database_url()
    if a.status:
        for v, ok in status(url):
            print(f"{'applied' if ok else 'pending'}  {v}")
        return 0
    applied = migrate(url)
    print("applied: " + (", ".join(applied) if applied else "nothing (up to date)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
