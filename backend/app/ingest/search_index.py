"""Build the chat entity index (kb.entity_search) from the retrieval views, and embed it (build plan slice R1).

    python -m backend.app.ingest.search_index build      # make search-index (make reset runs it last)
    python -m backend.app.ingest.search_index embed      # make search-embed: vectors through LiteLLM, optional

The index is derived: every build replaces it from the views, so it has no history (migration 0007). It only finds
*which* entity a student means; facts always come from the views (design doc principle 1).

Entities that share a normalised name across lists (the five skill vocabularies, workbook topics repeated per goal)
become one entry whose ``detail.members`` keeps every id, so a mention is not ambiguous between identical copies.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import psycopg
from psycopg.rows import dict_row

Embedder = Callable[[list[str]], list[list[float]]]
ALIASES = Path(__file__).resolve().parents[3] / "data" / "seed" / "retrieval" / "aliases.json"

# when one name exists in several skill lists, the entry's ref uses the first list here (the engine id is what
# mastery and goals are keyed on)
SKILL_LIST_ORDER = ("engine", "rubric", "course", "noncourse", "placement")
CODE = re.compile(r"^[A-Z]{2,5}\d{3}[A-Z]?$")


def norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def compact(s: Any) -> str:
    return norm(s).replace(" ", "")


def _aliases(*values: Iterable[Any] | Any) -> list[str]:
    out: list[str] = []
    for v in values:
        for x in (v if isinstance(v, (list, tuple, set)) else [v]):
            n = norm(x)
            if n and n not in out:
                out.append(n)
            if x and CODE.match(str(x).replace(" ", "").upper()):  # codes also match without the space
                c = compact(x)
                if c not in out:
                    out.append(c)
    return out


def _entries(c: psycopg.Connection) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(ref: str, typ: str, label: str, aliases: list[str], detail: Optional[dict[str, Any]] = None) -> None:
        out.append({"entity_ref": ref, "entity_type": typ, "label": label, "aliases": aliases,
                    "detail": detail or {}})

    for r in c.execute("SELECT code, title, engine_title, cross_listed, dept, in_catalogue, in_engine_kb "
                       "FROM kb.v_course_card ORDER BY code"):
        cross = [x for x in (r["cross_listed"] or []) if isinstance(x, str)]
        # R-D2: the catalogue title is the course's name; a different engine (placeholder) title would make
        # "fluid mechanics" match a catalogue course about mass transfer, so it is an alias only without a catalogue row
        engine_alias = [] if r["in_catalogue"] else [r["engine_title"]]
        add(f"course:{r['code']}", "course", f"{r['code']} {r['title'] or ''}".strip(),
            _aliases(r["code"], r["title"], engine_alias, cross, f"{r['code']} {r['title'] or ''}"),
            {"dept": r["dept"], "in_catalogue": r["in_catalogue"], "in_engine_kb": r["in_engine_kb"]})

    groups: dict[str, dict[str, Any]] = {}
    for r in c.execute("SELECT skill_id, name, skill_list, aliases FROM kb.v_skill"):
        key = norm(r["name"])
        if not key:
            continue
        g = groups.setdefault(key, {"label": r["name"], "members": [], "aliases": []})
        g["members"].append({"id": r["skill_id"], "list": r["skill_list"]})
        g["aliases"] += [a for a in (r["aliases"] or []) if isinstance(a, str)]
    for key, g in sorted(groups.items()):
        g["members"].sort(key=lambda m: (SKILL_LIST_ORDER.index(m["list"]), m["id"]))
        add(f"skill:{g['members'][0]['id']}", "skill", g["label"], _aliases(g["label"], g["aliases"]),
            {"members": g["members"]})

    tgroups: dict[str, dict[str, Any]] = {}
    for r in c.execute("SELECT topic_id, title, owner_kind, owner_id FROM kb.v_topic ORDER BY owner_kind, topic_id"):
        key = norm(r["title"])
        if not key:
            continue
        g = tgroups.setdefault(key, {"label": r["title"], "members": []})
        g["members"].append({"id": r["topic_id"], "owner_kind": r["owner_kind"], "owner": r["owner_id"]})
    for key, g in sorted(tgroups.items()):
        add(f"topic:{g['members'][0]['id']}", "topic", g["label"], _aliases(g["label"]), {"members": g["members"]})

    goals = c.execute("SELECT goal_id, name, goal_list, family, merged_into FROM kb.v_goal "
                      "ORDER BY goal_list, goal_id").fetchall()
    live = {g["goal_id"] for g in goals if g["merged_into"] is None}
    merged_names: dict[str, list[str]] = {}
    for r in goals:
        if r["merged_into"] is None:
            continue
        if r["merged_into"] in live:  # a duplicate of an indexed goal: its name finds that goal
            merged_names.setdefault(r["merged_into"], []).append(r["name"])
        else:
            # merged into a survey goal code ("survey:upsc"), which is no KB goal and has no index entry: left out,
            # "UPSC Civil Services" found nothing as a goal and resolved to a career (D115). Index it as itself,
            # with the merge target in the detail so a caller can follow it.
            add(f"goal:{r['goal_id']}", "goal", r["name"], _aliases(r["name"]),
                {"goal_list": r["goal_list"], "family": r["family"], "merged_into": r["merged_into"]})
    for r in goals:
        if r["merged_into"] is None:
            add(f"goal:{r['goal_id']}", "goal", r["name"], _aliases(r["name"], merged_names.get(r["goal_id"], [])),
                {"goal_list": r["goal_list"], "family": r["family"]})

    for r in c.execute("SELECT track_id, track_name, family_name, example_roles FROM kb.v_role_track ORDER BY 1"):
        roles = [x.strip() for x in re.split(r"[,;/]", r["example_roles"] or "") if x.strip()]
        add(f"track:{r['track_id']}", "role_track", r["track_name"], _aliases(r["track_name"], roles),
            {"family": r["family_name"]})

    for r in c.execute("SELECT career_id, name, base_role, aliases FROM kb.v_career ORDER BY 1"):
        add(f"career:{r['career_id']}", "career", r["name"],
            _aliases(r["name"], r["base_role"], [a for a in (r["aliases"] or []) if isinstance(a, str)]))

    for r in c.execute("SELECT resource_id, title, resource_list FROM kb.v_resource ORDER BY 1"):
        add(f"resource:{r['resource_id']}", "resource", r["title"], _aliases(r["title"]),
            {"resource_list": r["resource_list"]})

    for r in c.execute("SELECT opportunity_id, title, kind FROM kb.v_opportunity ORDER BY 1"):
        add(f"opportunity:{r['opportunity_id']}", "opportunity", r["title"], _aliases(r["title"]),
            {"kind": r["kind"]})

    seen: set[str] = set()  # ids are unique per family; a clash across families keeps the first, deterministically
    return [e for e in out if not (e["entity_ref"] in seen or seen.add(e["entity_ref"]))]  # type: ignore[func-returns-value]


def apply_nicknames(rows: list[dict[str, Any]], path: Path = ALIASES) -> list[str]:
    """Add the curated nicknames to their entries; returns the refs that are not in the KB (pending_reference)."""
    by_ref: dict[str, dict[str, Any]] = {}
    for e in rows:
        by_ref[e["entity_ref"]] = e
        fam = e["entity_ref"].split(":", 1)[0]
        for m in e["detail"].get("members", []):
            by_ref.setdefault(f"{fam}:{m['id']}", e)
    pending: list[str] = []
    for nick, refs in json.loads(path.read_text(encoding="utf-8"))["aliases"].items():
        n = norm(nick)
        for ref in refs:
            e = by_ref.get(ref)
            if e is None:
                pending.append(ref)
            elif n and n not in e["aliases"]:
                e["aliases"].append(n)
    return sorted(set(pending))


def build(conninfo: str) -> dict[str, Any]:
    """Replace kb.entity_search from the views in one transaction. Returns counts per entity type."""
    with psycopg.connect(conninfo, row_factory=dict_row) as c:
        rows = _entries(c)
        pending = apply_nicknames(rows)
        with c.transaction():
            c.execute("DELETE FROM kb.entity_search")
            with c.cursor() as cur:
                cur.executemany(
                    "INSERT INTO kb.entity_search (entity_ref, entity_type, label, aliases, search_text, tsv, tsv_en, "
                    "detail) VALUES (%s, %s, %s, %s, %s, to_tsvector('simple', %s), to_tsvector('english', %s), %s)",
                    # tsv_en (0030) is stemmed for the hybrid keyword leg; tsv stays 'simple' for codes
                    [(e["entity_ref"], e["entity_type"], e["label"], e["aliases"],
                      " ".join(e["aliases"]) or norm(e["label"]), " ".join(e["aliases"]) or norm(e["label"]),
                      " ".join(e["aliases"]) or norm(e["label"]),
                      psycopg.types.json.Jsonb(e["detail"])) for e in rows])
        by_type: dict[str, int] = {}
        for e in rows:
            by_type[e["entity_type"]] = by_type.get(e["entity_type"], 0) + 1
    return {"entities": len(rows), "by_type": by_type, "pending_reference": pending}


# ---------------------------------------------------------------- embeddings (optional, derived)
def _text(row: dict[str, Any]) -> str:
    extra = [a for a in row["aliases"] if a != norm(row["label"])][:6]
    return f"{row['label']}. {', '.join(extra)}".strip(" .,")


def text_hash(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def embed_pending(conninfo: str, embedder: Embedder, model: str, *, batch: int = 50) -> dict[str, Any]:
    """Embed every index row whose text under ``model`` is missing or changed. Safe to stop and rerun; a failure
    leaves the rest pending and resolution simply skips the embedding step."""
    with psycopg.connect(conninfo, row_factory=dict_row, autocommit=True) as c:
        have = {r["entity_ref"]: r["text_hash"] for r in c.execute(
            "SELECT entity_ref, text_hash FROM kb.entity_embedding WHERE model = %s", (model,))}
        rows = c.execute("SELECT entity_ref, label, aliases FROM kb.entity_search ORDER BY entity_ref").fetchall()
        todo = [(r["entity_ref"], _text(r)) for r in rows if have.get(r["entity_ref"]) != text_hash(_text(r))]
        done, error = 0, None
        for i in range(0, len(todo), batch):
            chunk = todo[i:i + batch]
            try:
                vecs = embedder([t for _, t in chunk])
            except Exception as e:  # noqa: BLE001
                error = str(e)[:300]
                break
            with c.transaction():
                for (ref, t), v in zip(chunk, vecs):
                    c.execute("INSERT INTO kb.entity_embedding (entity_ref, model, text_hash, dims, vector) "
                              "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (entity_ref, model) DO UPDATE SET "
                              "text_hash = EXCLUDED.text_hash, dims = EXCLUDED.dims, vector = EXCLUDED.vector, "
                              "embedded_at = now()", (ref, model, text_hash(t), len(v), [float(x) for x in v]))
            done += len(chunk)
    return {"model": model, "entities": len(rows), "embedded": done, "unchanged": len(rows) - len(todo),
            "pending": len(todo) - done, "error": error}


def main(argv: Optional[list[str]] = None) -> int:
    from backend.app.db.database import database_url

    ap = argparse.ArgumentParser(prog="backend.app.ingest.search_index")
    ap.add_argument("cmd", choices=["build", "embed"])
    a = ap.parse_args(argv)
    url = database_url()
    if a.cmd == "build":
        print(build(url))
    else:
        from backend.app.ingest.careers import embedding_model, litellm_embedder  # one embedder for the KB (D24)

        model = embedding_model()
        print(embed_pending(url, litellm_embedder(model, "document"), model))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
