"""Copy one embedding model's stored vectors from a source database into DATABASE_URL (D61).

    python -m backend.app.db.copy_embeddings [--model openai/text-embedding-3-small] [--source-env DATABASE_URL]

The initial-state snapshot (backend/app/db/snapshot.py) takes its vectors from Supabase this way instead of
embedding again: the openai/text-embedding-3-small vectors were made there once (scripts/embed_to_supabase.py).
The source is only read. Every ``kb.*_embedding`` table of the target is copied for that model, over the columns
both databases have; the target's rows of that model are replaced. Rows whose text changed since (their text_hash
no longer matches the loaders') still serve similarity search; an ``*-embed`` pass would re-embed them.

The source URL is read from the repository's .env file (``--source-env``, default DATABASE_URL), not from the process
environment, because the snapshot build points DATABASE_URL at the snapshot being built.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

import psycopg
from psycopg import sql

REPO = Path(__file__).resolve().parents[3]

# Source rows keyed differently from what the loaders and consumers use, rewritten while copying.
# scripts/embed_to_supabase.py keyed NPTEL lectures "<course_id>:<n>"; nptel.lecture_owner (and every join on it,
# e.g. nptel_topics) uses "<course_id>#<n>", so copied as they were none of the 31,700 lecture vectors was found.
KEY_FIXES: dict[str, dict[str, str]] = {
    "nptel_embedding": {"owner_id": "CASE WHEN owner_kind = 'lecture' THEN regexp_replace(owner_id, "
                                    "'^([^:#]+):([0-9]+)$', '\\1#\\2') ELSE owner_id END"},
}


def source_url(var: str = "DATABASE_URL") -> str:
    """The value of ``var`` in .env (EMBEDDING_SOURCE_DATABASE_URL in the environment wins)."""
    if os.getenv("EMBEDDING_SOURCE_DATABASE_URL"):
        return os.environ["EMBEDDING_SOURCE_DATABASE_URL"]
    import envfile
    p = REPO / ".env"
    vals = envfile._parse(p.read_text(encoding="utf-8")) if p.is_file() else {}
    url = vals.get(var)
    if not url:
        raise SystemExit(f"no {var} in .env to copy embeddings from")
    return url


def copy(target: str, source: str, model: str) -> dict[str, Any]:
    out: dict[str, Any] = {"model": model, "tables": {}}
    with psycopg.connect(source, connect_timeout=30) as src, psycopg.connect(target) as dst:
        src.read_only = True
        tables = [r[0] for r in dst.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'kb' AND table_type = 'BASE TABLE' "
            "AND table_name LIKE '%%embedding' ORDER BY 1")]
        for t in tables:
            tcols = [r[0] for r in dst.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'kb' AND table_name = %s "
                "ORDER BY ordinal_position", (t,))]
            scols = {r[0] for r in src.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'kb' AND table_name = %s",
                (t,))}
            if "model" not in tcols or not scols:
                out["tables"][t] = {"skipped": "no model column / not in the source"}
                continue
            cols = [c for c in tcols if c in scols]
            col_sql = ", ".join(f'"{c}"' for c in cols)
            fixes = KEY_FIXES.get(t, {})
            sel_sql = ", ".join(f'{fixes[c]} AS "{c}"' if c in fixes else f'"{c}"' for c in cols)
            with dst.transaction():
                dst.execute(f"DELETE FROM kb.{t} WHERE model = %s", (model,))
                n = 0
                with src.cursor().copy(f"COPY (SELECT {sel_sql} FROM kb.{t} WHERE model = "
                                       f"{sql.Literal(model).as_string(src)}) TO STDOUT") as cin, \
                        dst.cursor().copy(f"COPY kb.{t} ({col_sql}) FROM STDIN") as cout:
                    for chunk in cin:
                        cout.write(chunk)
                n = dst.execute(f"SELECT count(*) FROM kb.{t} WHERE model = %s", (model,)).fetchone()[0]
            out["tables"][t] = {"rows": n}
    out["total"] = sum(v.get("rows", 0) for v in out["tables"].values())
    return out


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.db.copy_embeddings")
    ap.add_argument("--model", default=None, help="default: the configured embedding model")
    ap.add_argument("--source-env", default="DATABASE_URL", help=".env variable holding the source URL")
    a = ap.parse_args(argv)
    if a.model is None:
        from backend.app.ingest.careers import embedding_model
        a.model = embedding_model()
    target, source = database_url(), source_url(a.source_env)
    if target == source:
        print("source and target are the same database; nothing to do")
        return 1
    out = copy(target, source, a.model)
    print(json.dumps(out))
    return 0 if out["total"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
