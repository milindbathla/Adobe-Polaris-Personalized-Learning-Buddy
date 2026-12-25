"""Database snapshots: the seeded state built once, then copied or restored in seconds (D60).

    python -m backend.app.db.snapshot status            # which snapshots exist, and whether they are current
    python -m backend.app.db.snapshot build initial     # build (or reuse) a snapshot now
    python -m backend.app.db.snapshot restore --yes     # make the local working database the initial state

Two levels, each a Postgres database kept as a template on the local server (never Supabase):

  seed      migrations + every seed loader (``reset()``: KB, the six seed personas, reference data, workbooks,
            catalogue, rubric, careers, research map, NPTEL, question bank, minors, chat search index). The per-test
            databases are copies of it (``devdb.SeededDatabases``).
  initial   ``seed`` + the steps ``reset()`` leaves to separate passes: every catalogue course and UG programme
            in the engine KB (engine-courses), the embedding vectors (openai/text-embedding-3-small, copied from
            Supabase by copy_embeddings, D61: Supabase must be reachable when this level is built), the NPTEL topic
            links and the onboarding concept index. This is "the database fully booted, before any student has used it". ``make reset`` restores the
            local working database from it.

A snapshot is named by a fingerprint of everything that shapes its data: migrations, seed files, the source
workbooks (xls/), the loader code and, for ``initial``, the embedding model. While the fingerprint is unchanged the
snapshot is reused and nothing is seeded; when it changes, the next use builds a new one once and drops the old
one. Builds run under an advisory lock, so two test runs never build the same snapshot twice. A finished snapshot
does not accept connections (ALLOW_CONNECTIONS false): nothing can write to it by accident, it is only copied.

Each build step runs as its own process (the same module commands as the Makefile targets) with DATABASE_URL
pointed at the snapshot being built, so the steps are exactly the ``make`` ones and the caller's process (a test
session) is not redirected to that database.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql

REPO =Path(__file__).resolve().parents[3]
LEVELS = ("seed", "initial")
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "")

# what shapes each level's data (paths relative to the repository); a directory means every file under it
SEED_INPUTS = ("backend/migrations", "backend/app/ingest", "backend/app/seed", "backend/app/db/reset.py",
               "backend/app/db/migrate.py", "data/seed", "data/student_state/seed",
               "data/kb", "xls", "testing/gateway_e2e/personas.json", "config",
               "recommendation_system/src/pg_store.py", "recommendation_system/src/kb_sources.py",
               "recommendation_system/src/models.py")
INITIAL_INPUTS = SEED_INPUTS + ("onboarding/similarity.py", "onboarding/config.py",
                                 "backend/app/db/copy_embeddings.py")

# the passes reset() leaves out, in the Makefile's order (module, arguments)
# D61: the vectors are openai/text-embedding-3-small copied from Supabase (read-only); then the embed passes
# re-embed, through OpenRouter, only the rows whose text_hash differs from the loaders' text (the Supabase script
# embedded a shorter layout: all NPTEL, ~30% of entity / faculty rows), overwriting them in place. The NPTEL topic
# links and the onboarding index are built from the result (no model call).
INITIAL_STEPS = (
    ("backend.app.ingest.engine_courses", ["load"]),
    ("backend.app.db.copy_embeddings", []),
    ("backend.app.ingest.careers", ["embed"]),
    ("backend.app.ingest.research_map", ["embed"]),
    ("backend.app.ingest.nptel", ["embed"]),
    ("backend.app.ingest.search_index", ["embed"]),
    ("backend.app.ingest.nptel_topics", ["build"]),
    ("onboarding", ["index"]),
)
EMBEDDING_SOURCE = "copied from the .env DATABASE_URL (Supabase), mismatched rows re-embedded"
_SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", "__MACOSX"}


class SnapshotError(RuntimeError):
    pass


# ---------------------------------------------------------------------------------------------- fingerprint
def _files(paths: Iterable[str]) -> list[Path]:
    out: list[Path] = []
    for rel in paths:
        p = REPO / rel
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            # Office / LibreOffice lock files exist only while a workbook is open: never an input
            out += [f for f in p.rglob("*") if f.is_file() and not (_SKIP_PARTS & set(f.parts))
                    and f.suffix not in (".pyc",) and not f.name.startswith(("~$", ".~lock"))]
    return sorted(set(out))


def fingerprint(level: str) -> str:
    """12 hex characters over the content of every input file (path and bytes) and the level's settings."""
    if level not in LEVELS:
        raise SnapshotError(f"unknown snapshot level {level!r}; one of {LEVELS}")
    h = hashlib.sha1(level.encode())
    for f in _files(INITIAL_INPUTS if level == "initial" else SEED_INPUTS):
        h.update(str(f.relative_to(REPO)).replace("\\", "/").encode())
        with open(f, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    # the build steps themselves (not this module's other code: changing restore / status must not force a rebuild)
    h.update(repr(INITIAL_STEPS if level == "initial" else ("backend.app.db.reset", ["--yes"])).encode())
    if level == "initial":
        h.update(("embedding=" + embedding_model() + "; " + EMBEDDING_SOURCE).encode())
    return h.hexdigest()[:12]


def embedding_model() -> str:
    try:
        from backend.app.ingest.careers import embedding_model as em
        return em()
    except Exception:  # noqa: BLE001
        return os.getenv("EMBEDDING_MODEL") or "openai/text-embedding-3-small"


def snapshot_name(level: str, fp: Optional[str] = None) -> str:
    return f"snap_{level}_{fp or fingerprint(level)}"


# ---------------------------------------------------------------------------------------------- server access
def server_url() -> str:
    """A role on the local server that may create databases: TEST_DATABASE_URL, else LOCAL_DATABASE_URL."""
    import envfile
    envfile.load()
    url = os.getenv("TEST_DATABASE_URL") or os.getenv("LOCAL_DATABASE_URL")
    if not url:
        raise SnapshotError("set LOCAL_DATABASE_URL (or TEST_DATABASE_URL) to the local Postgres")
    require_local(url)
    return url


def require_local(url: str) -> None:
    host = (urlsplit(url).hostname or "").lower()
    if host not in LOCAL_HOSTS:
        raise SnapshotError(f"snapshots live on the local Postgres only; refusing host {host!r} (Supabase cannot "
                            "create databases from a template)")


def _db_url(base: str, dbname: str) -> str:
    return urlunsplit(urlsplit(base)._replace(path="/" + dbname))


def _ident(name: str) -> str:
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", name):
        raise SnapshotError(f"bad database name {name!r}")
    return '"' + name + '"'


def _admin(base: str) -> psycopg.Connection:
    return psycopg.connect(_db_url(base, "postgres"), autocommit=True)


def _exists(c: psycopg.Connection, name: str) -> bool:
    return c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is not None


def _complete(c: psycopg.Connection, name: str) -> bool:
    row = c.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = %s",
                    (name,)).fetchone()
    return bool(row and row[0] and row[0].startswith("complete "))


def _kick(c: psycopg.Connection, name: str) -> None:
    c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> "
              "pg_backend_pid()", (name,))


def _drop(c: psycopg.Connection, name: str) -> None:
    if _exists(c, name):
        c.execute(f"ALTER DATABASE {_ident(name)} ALLOW_CONNECTIONS true")
        _kick(c, name)
        c.execute(f"DROP DATABASE IF EXISTS {_ident(name)} WITH (FORCE)")


# ---------------------------------------------------------------------------------------------- build
def _run(module: str, args: list[str], url: str, log: list[str]) -> None:
    env = {**os.environ, "DATABASE_URL": url, "KB_DATABASE_URL": url, "RETRIEVAL_DATABASE_URL": url,
           "ASSESSMENT_DATABASE_URL": url, "PYTHONIOENCODING": "utf-8"}
    t0 = time.perf_counter()
    p = subprocess.run([sys.executable, "-m", module, *args], cwd=REPO, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    secs = time.perf_counter() - t0
    tail = (p.stdout or "").strip().splitlines()[-3:]
    log.append(f"{module} {' '.join(args)}: exit {p.returncode} in {secs:.0f}s" + (f" | {' / '.join(tail)}"
                                                                                    if tail else ""))
    if p.returncode != 0:
        raise SnapshotError(f"{module} {' '.join(args)} failed (exit {p.returncode}): "
                            f"{(p.stderr or p.stdout or '')[-1500:]}")


def _build(c: psycopg.Connection, base: str, level: str, target: str, log: list[str]) -> None:
    """Fill ``target`` (already created) with the level's data."""
    url = _db_url(base, target)
    if level == "seed":
        _run("backend.app.db.reset", ["--yes"], url, log)
        return
    for module, args in INITIAL_STEPS:
        _run(module, args, url, log)


def ensure(level: str, base: Optional[str] = None, quiet: bool = True) -> str:
    """The current snapshot's database name for ``level``, built first if it is missing or out of date."""
    base = base or server_url()
    require_local(base)
    fp = fingerprint(level)
    name = snapshot_name(level, fp)
    with _admin(base) as c:
        if _exists(c, name) and _complete(c, name):
            return name
        # one builder per level at a time; a second caller waits here, then finds the finished snapshot
        c.execute("SELECT pg_advisory_lock(hashtext(%s))", (f"snapshot:{level}",))
        try:
            if _exists(c, name) and _complete(c, name):
                return name
            log: list[str] = []
            t0 = time.perf_counter()
            work = f"snapbuild_{level}_{fp}"
            _drop(c, work)
            if level == "initial":
                src = ensure("seed", base, quiet)
                c.execute(f"CREATE DATABASE {_ident(work)} TEMPLATE {_ident(src)}")
            else:
                c.execute(f"CREATE DATABASE {_ident(work)}")
            if not quiet:
                print(f"building snapshot {name} (first use after a change; later uses copy it)", flush=True)
            try:
                _build(c, base, level, work, log)
            except Exception:
                _drop(c, work)
                raise
            _kick(c, work)
            _drop(c, name)  # an incomplete one of the same name
            c.execute(f"ALTER DATABASE {_ident(work)} RENAME TO {_ident(name)}")
            secs = time.perf_counter() - t0
            note = f"complete {time.strftime('%Y-%m-%dT%H:%M:%S')} in {secs:.0f}s; " + " ; ".join(log)
            c.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(sql.Identifier(name),
                                                                      sql.Literal(note[:3000])))
            c.execute(f"ALTER DATABASE {_ident(name)} ALLOW_CONNECTIONS false")
            # older snapshots of this level are no longer used: free their disk (never the pinned one, D63)
            keep = {name, _pinned_name()}
            for (old,) in c.execute("SELECT datname FROM pg_database WHERE datname LIKE %s",
                                    (f"snap_{level}_%",)).fetchall():
                if old not in keep:
                    _drop(c, old)
            if not quiet:
                print(f"snapshot {name} built in {secs:.0f}s", flush=True)
            return name
        finally:
            c.execute("SELECT pg_advisory_unlock(hashtext(%s))", (f"snapshot:{level}",))


def clone(level: str, dbname: str, base: Optional[str] = None) -> str:
    """A new database ``dbname`` copied from the level's snapshot (about a second). Returns its URL."""
    base = base or server_url()
    src = ensure(level, base)
    with _admin(base) as c:
        c.execute(f"CREATE DATABASE {_ident(dbname)} TEMPLATE {_ident(src)}")
    return _db_url(base, dbname)


# ---------------------------------------------------------------------------------------------- restore
RUNTIME_CALENDAR = REPO / "data" / "runtime" / "calendar" / "students"
SAMPLE_CALENDAR = REPO / "data" / "student_state" / "samples" / "calendar"


def restore(target_url: Optional[str] = None) -> dict[str, str]:
    """Make the local working database exactly the initial state: every student, memory, onboarding session and
    edit made since (including edits to course data) is gone; the seed personas and the full KB are as built.
    The app's runtime calendar files are reset to the persona samples too (calendars live outside the database)."""
    import envfile
    envfile.load()
    target_url = target_url or os.getenv("LOCAL_DATABASE_URL")
    if not target_url:
        raise SnapshotError("LOCAL_DATABASE_URL is not set")
    require_local(target_url)
    target = (urlsplit(target_url).path or "/").lstrip("/")
    if not target or target.startswith(("snap_", "snapbuild_")):
        raise SnapshotError(f"refusing to restore into {target!r}")
    owner = urlsplit(target_url).username or None
    base = server_url()
    # the pinned snapshot, never rebuilt here (D63): a new one is built only by `make snapshot`, after new data
    src = pinned(base)
    note = ""
    if src is None:  # nothing pinned yet (first use on a machine): build once, then pin it
        src = ensure("initial", base, quiet=False)
        pin(src)
    elif src != snapshot_name("initial"):
        note = ("the pinned snapshot predates the current inputs (seed files, loaders, config); it is restored as "
                "pinned. Run `make snapshot` to build and pin a new one after ingesting new data.")
    with _admin(base) as c:
        if _exists(c, target):
            _kick(c, target)
            c.execute(f"DROP DATABASE {_ident(target)} WITH (FORCE)")
        c.execute(f"CREATE DATABASE {_ident(target)} TEMPLATE {_ident(src)}"
                  + (f" OWNER {_ident(owner)}" if owner and re.fullmatch(r"[a-z_][a-z0-9_]*", owner) else ""))
    # a migration added after the snapshot was built applies on top (migrations are additive, CLAUDE.md 9.1)
    from .migrate import migrate
    applied = migrate(target_url)
    copied = reset_runtime_calendars()
    return {"database": target, "snapshot": src, "calendar": str(RUNTIME_CALENDAR.relative_to(REPO)),
            "calendars": ", ".join(copied), "migrations_applied": ", ".join(applied) or "none", "note": note}


# ---------------------------------------------------------------------------------------------- pin (D63)
PIN_FILE = REPO / "data" / "runtime" / "snapshot_pin.json"


def pinned(base: Optional[str] = None) -> Optional[str]:
    """The pinned initial snapshot's name, when the pin file names one that exists on the server."""
    import json
    try:
        name = json.loads(PIN_FILE.read_text(encoding="utf-8")).get("initial")
    except (OSError, ValueError):
        return None
    if not name:
        return None
    with _admin(base or server_url()) as c:
        return name if _exists(c, name) and _complete(c, name) else None


def pin(name: str) -> None:
    import json
    PIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    PIN_FILE.write_text(json.dumps({"initial": name, "pinned_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                    "note": "make reset restores this snapshot; make snapshot builds and pins a new "
                                            "one (D63)"}, indent=1) + "\n", encoding="utf-8")


def _pinned_name() -> Optional[str]:
    import json
    try:
        return json.loads(PIN_FILE.read_text(encoding="utf-8")).get("initial")
    except (OSError, ValueError):
        return None


def persona_ids() -> set[str]:
    """The seed personas (data/student_state/seed/students/<id>.json): the only students of the initial state."""
    d = REPO / "data" / "student_state" / "seed" / "students"
    return {p.stem for p in d.glob("*.json")} if d.exists() else set()


def reset_runtime_calendars() -> list[str]:
    """The runtime calendar folder := the seed personas' sample calendars only. The sample folder also holds
    calendars of students an onboarding run created before D60 (S5000, S5003, committed in d3776ad); copying those
    would hand their study blocks to the next student given the same id."""
    if RUNTIME_CALENDAR.exists():
        shutil.rmtree(RUNTIME_CALENDAR)
    RUNTIME_CALENDAR.mkdir(parents=True, exist_ok=True)
    keep = persona_ids()
    copied = []
    if SAMPLE_CALENDAR.exists():
        for p in sorted(SAMPLE_CALENDAR.iterdir()):
            if p.is_dir() and p.name in keep:
                shutil.copytree(p, RUNTIME_CALENDAR / p.name)
                copied.append(p.name)
    return copied


def status(base: Optional[str] = None) -> list[dict[str, str]]:
    base = base or server_url()
    out = []
    with _admin(base) as c:
        for level in LEVELS:
            want = snapshot_name(level)
            for (name,) in c.execute("SELECT datname FROM pg_database WHERE datname LIKE %s ORDER BY 1",
                                     (f"snap_{level}_%",)).fetchall():
                out.append({"level": level, "name": name, "current": str(name == want),
                            "complete": str(_complete(c, name))})
            if not any(r["name"] == want for r in out):
                out.append({"level": level, "name": want, "current": "True", "complete": "missing"})
    return out


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="backend.app.db.snapshot")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    b = sub.add_parser("build")
    b.add_argument("level", choices=LEVELS)
    r = sub.add_parser("restore")
    r.add_argument("--yes", action="store_true", help="confirm: discards every student, memory and edit since")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        pin_name = _pinned_name()
        for row in status():
            mark = "  <- pinned (make reset restores this)" if row["name"] == pin_name else ""
            print(f"{row['level']:8} {row['name']:32} current={row['current']:5} complete={row['complete']}{mark}")
        return 0
    if a.cmd == "build":
        name = ensure(a.level, quiet=False)
        if a.level == "initial":  # the deliberate rebuild (after ingesting new data) moves the pin
            pin(name)
            print(f"pinned {name}: make reset restores it from now on")
        print(name)
        return 0
    if not a.yes:
        print("refusing to restore without --yes (this discards every student, memory and edit made since the "
              "initial state)")
        return 2
    out = restore()
    print(f"restored {out['database']} from {out['snapshot']}; migrations applied: {out['migrations_applied']}; "
          f"runtime calendars reset in {out['calendar']} ({out['calendars']})")
    if out["note"]:
        print("note:", out["note"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
