"""Refresh kb.v_material, the lecture-material search view chat reads (migration 0034, D110).

    python -m backend.app.ingest.material_index            # uses DATABASE_URL (or the local dev server)

The view is derived from kb.nptel_lecture and kb.nptel_course, so it is refreshed after an NPTEL load (``nptel load``
calls ``refresh``). CONCURRENTLY keeps chat reading the old rows while the new ones are built.
"""
from __future__ import annotations

from typing import Any


def refresh(conn: Any) -> int:
    """Rebuild the view; returns its row count. Falls back to a blocking refresh on a never-populated view."""
    try:
        conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY kb.v_material")
    except Exception:  # noqa: BLE001  CONCURRENTLY needs a populated view
        conn.rollback() if not getattr(conn, "autocommit", True) else None
        conn.execute("REFRESH MATERIALIZED VIEW kb.v_material")
    row = conn.execute("SELECT count(*) AS n FROM kb.v_material").fetchone()
    return int(row["n"] if isinstance(row, dict) else row[0])


def main() -> int:
    import psycopg

    from backend.app.db.database import database_url
    with psycopg.connect(database_url(), autocommit=True) as c:
        print(f"kb.v_material: {refresh(c)} lectures")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
