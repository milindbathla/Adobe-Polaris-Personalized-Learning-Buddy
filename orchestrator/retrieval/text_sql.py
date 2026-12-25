"""Text-to-SQL over the knowledge base: the chat model writes one SELECT, code checks it and runs it.

Why (decision of 2026-12-09, replacing "the LLM never writes SQL" of the retrieval design): a fixed table of question
types could not answer a question shape nobody had listed ("which courses are compulsory next semester" had no
route although kb.v_semester_course holds the answer). The model now reads what the database holds (``schema``) and
writes the query itself; nothing here lists question types.

What the model reads is built from the database, never typed here: every view it may query, its columns and types,
the view's comment (what a row is, migration 0042), and on request the values actually found in each column.

Safety, in three layers:
1. ``check_sql``: one statement; a SELECT, or UNION / INTERSECT / EXCEPT of SELECTs, WITH allowed; nothing that
   writes, locks or changes the session anywhere in it; every relation is an allowed view or a CTE of the query;
   no function from the blocked families (settings and roles, files, sleeping, xml query runners, sequences,
   large objects, dblink, server admin).
2. ``KBReader.scoped_rows``: run as the role kb_sql in a read-only transaction that is always rolled back, with the
   retrieval statement timeout and row cap.
3. The database: kb_sql may read the kb views and, of student data, only student.my_* views, which filter on the
   session's student. A query cannot read another student's record even if the checker missed something.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional

import sqlglot
from sqlglot import exp

from .db import KBReader

# provenance columns: still queryable, left out of the compact list to keep it short
PROVENANCE = frozenset({"source_type", "source_url", "ingest_run_id", "ingested_at", "as_of_semester", "built_at",
                        "origin", "version", "valid_from", "invalid_at"})
# function families that reach outside a plain read: settings and roles, files, waiting, dynamic queries, sequences,
# large objects, other databases, server administration
BLOCKED_PREFIXES = ("pg_", "lo_", "dblink", "set_config", "current_setting", "nextval", "setval", "currval",
                    "txid_", "query_to_", "table_to_", "cursor_to_", "schema_to_", "database_to_")
BLOCKED_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
                 exp.Set, exp.Lock, exp.TruncateTable, exp.Copy, exp.Transaction, exp.Commit, exp.Rollback, exp.Into)
ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)
FACT_ROWS = 60          # rows shown to the model; the rest is counted
VALUE_CHARS = 300       # one value in a fact line
CARD_TTL_S = 600
ENUM_MAX = 12           # a text column with at most this many values lists them all


class SQLRefused(ValueError):
    """The query is not allowed; the message says why, for the model to fix it."""


@dataclass
class ViewInfo:
    name: str                     # schema.view
    comment: str
    columns: list[tuple[str, str]] = field(default_factory=list)   # (column, type)
    notes: dict[str, str] = field(default_factory=dict)            # column -> its comment (migration 0043)


# ------------------------------------------------------------------ the schema card

class Schema:
    """The views the model may query, read from the catalogue (pg_catalog, so it also sees the views kb_sql may read
    and the session's own role may not). Cached for a few minutes; a new view shows up without a restart."""

    def __init__(self, reader: KBReader):
        self.reader = reader
        self._views: dict[str, ViewInfo] = {}
        self._at = 0.0
        self._detail: dict[str, tuple[float, str]] = {}
        self._lock = threading.Lock()

    def views(self) -> dict[str, ViewInfo]:
        with self._lock:
            if self._views and time.time() - self._at < CARD_TTL_S:
                return self._views
        rows = self.reader.bulk(
            "SELECT n.nspname AS schema, c.relname AS view, a.attname AS col, "
            "       format_type(a.atttypid, a.atttypmod) AS type, obj_description(c.oid, 'pg_class') AS comment, "
            "       col_description(c.oid, a.attnum) AS note "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
            "WHERE c.relkind IN ('v', 'm') AND (n.nspname = 'kb' OR (n.nspname = 'student' AND c.relname LIKE 'my\\_%%')) "
            "  AND has_table_privilege('kb_sql', c.oid, 'SELECT') "
            "ORDER BY n.nspname, c.relname, a.attnum")
        out: dict[str, ViewInfo] = {}
        for r in rows:
            name = f"{r['schema']}.{r['view']}"
            v = out.setdefault(name, ViewInfo(name, " ".join((r["comment"] or "").split())))
            v.columns.append((r["col"], r["type"]))
            if r["note"]:
                v.notes[r["col"]] = " ".join(r["note"].split())
        with self._lock:
            self._views, self._at = out, time.time()
        return out

    def index(self) -> str:
        """One block per view: name, what a row is, columns with their types (provenance columns left out)."""
        lines = []
        for v in self.views().values():
            cols = ", ".join(f"{c} {_short_type(t)}" for c, t in v.columns if c not in PROVENANCE)
            lines.append(f"{v.name}: {v.comment or '(no description)'}\n  columns: {cols}")
            lines += [f"  - {c}: {n}" for c, n in v.notes.items()]
        return "\n".join(lines)

    def detail(self, name: str, student_id: str) -> str:
        """The values actually in each column of one view: all of them for a column with few, else examples."""
        views = self.views()
        v = views.get(name) or views.get(f"kb.{name}") or views.get(f"student.{name}")
        if v is None:
            raise SQLRefused(f"unknown view {name!r}; the views are: {', '.join(views)}")
        own = v.name.startswith("student.")
        if not own:
            with self._lock:
                hit = self._detail.get(v.name)
            if hit and time.time() - hit[0] < CARD_TTL_S:
                return hit[1]
        # over the whole view, not a sample: a sample of a programme x semester table shows one programme only
        parts = ["count(*) AS n"]
        for i, (c, t) in enumerate(v.columns):
            ident = '"' + c.replace('"', '""') + '"'
            if t in ("jsonb", "json"):
                parts.append(f"(array_agg({ident}::text) FILTER (WHERE {ident} IS NOT NULL AND {ident}::text "
                             f"NOT IN ('[]', '{{}}', 'null')))[1] AS e{i}")
            else:
                parts.append(f"count(DISTINCT {ident}) AS d{i}")
                parts.append(f"(array_agg(DISTINCT {ident}::text) FILTER (WHERE {ident} IS NOT NULL "
                             f"AND {ident}::text <> ''))[1:{ENUM_MAX + 1}] AS v{i}")
        q = f"SELECT {', '.join(parts)} FROM {v.name}"
        _, rows, _ = self.reader.scoped_rows(q, student_id, cap=1)
        r = rows[0]
        out = [f"{v.name} ({r['n']} rows): {v.comment or '(no description)'}"]
        for i, (c, t) in enumerate(v.columns):
            st = _short_type(t)
            note = f" ({v.notes[c]})" if c in v.notes else ""
            if t in ("jsonb", "json"):
                ex = r[f"e{i}"]
                out.append(f"  {c} {st}: " + (f"e.g. {_cut(ex, 160)}" if ex else "always empty") + note)
                continue
            d, vals = r[f"d{i}"], r[f"v{i}"] or []
            if not d:
                out.append(f"  {c} {st}: always empty{note}")
            elif d <= ENUM_MAX and t in ("text", "character varying"):
                out.append(f"  {c} {st}: values {', '.join(vals)}{note}")
            else:
                out.append(f"  {c} {st}: {d} different, e.g. {', '.join(_cut(x, 60) for x in vals[:3])}{note}")
        text = "\n".join(out)
        if not own:
            with self._lock:
                self._detail[v.name] = (time.time(), text)
        return text


def _short_type(t: str) -> str:
    return {"character varying": "text", "double precision": "float", "timestamp with time zone": "timestamptz",
            "timestamp without time zone": "timestamp"}.get(t, t)


# ------------------------------------------------------------------ search by meaning (knowledge.search)

# kind the model names -> entity_search.entity_type, and the column its id joins in the views
SEARCH_KINDS = {"course": ("course", "kb.v_course_card.code"), "skill": ("skill", "kb.v_skill.skill_id"),
                "topic": ("topic", "kb.v_topic.topic_id"), "goal": ("goal", "kb.v_goal.goal_id"),
                "career": ("career", "kb.v_career.career_id"), "track": ("role_track", "kb.v_role_track.track_id"),
                "resource": ("resource", "kb.v_resource.resource_id"),
                "opportunity": ("opportunity", "kb.v_opportunity.opportunity_id")}
SEARCH_POOL = 300       # word-match candidates read per search
LABEL_BONUS = 0.2       # the whole phrase in the item's name


class Search:
    """Ranked matches for a phrase, by words and by meaning, for any kind of item: the general part of the old
    question-type tools (hybrid.py, D84) without their per-type rules. The model then uses the ids in its own SQL.

    Words: the share of the phrase's stemmed words an item's search text holds (kb.entity_search.tsv_en), plus a
    bonus when its name holds the whole phrase. Meaning: cosine of the phrase's embedding against the stored vectors
    (kb.entity_embedding), when an embedder is configured and the phrase has two or more content words. The two
    are merged by hybrid.fuse, the same reciprocal-rank fusion the old tools used."""

    def __init__(self, reader: KBReader, model: Optional[str]):
        self.reader, self.model = reader, model
        self._vecs: dict[str, tuple[list[str], Any]] = {}
        self._lock = threading.Lock()

    def _vectors(self, etype: str) -> tuple[list[str], Any]:
        import numpy as np
        with self._lock:
            if etype in self._vecs:
                return self._vecs[etype]
        rows = self.reader.bulk("SELECT e.entity_ref, e.vector FROM kb.entity_embedding e JOIN kb.entity_search s "
                                "USING (entity_ref) WHERE e.model = %s AND s.entity_type = %s", (self.model, etype))
        refs, mat = [], []
        for r in rows:
            v = np.asarray(r["vector"], dtype=np.float32)
            n = float(np.linalg.norm(v))
            if n > 0:
                refs.append(r["entity_ref"]), mat.append(v / n)
        got = (refs, np.stack(mat) if mat else None)
        with self._lock:
            self._vecs[etype] = got
        return got

    def find(self, phrase: str, kind: str, limit: int = 15) -> dict[str, Any]:
        from . import hybrid
        if kind not in SEARCH_KINDS:
            raise SQLRefused(f"unknown kind {kind!r}; one of {', '.join(SEARCH_KINDS)}")
        phrase = " ".join((phrase or "").split())[:200]
        if not phrase:
            raise SQLRefused("the search phrase is empty")
        etype, joins = SEARCH_KINDS[kind]
        rows = self.reader.bulk(
            "WITH q AS (SELECT lex FROM unnest(tsvector_to_array(to_tsvector('english', %s))) lex), "
            "n AS (SELECT greatest(count(*), 1)::float AS n FROM q) "
            "SELECT s.entity_ref, s.label, count(*)::float / (SELECT n FROM n) "
            "       + CASE WHEN s.label ILIKE '%%' || %s || '%%' THEN %s ELSE 0 END AS lex "
            "FROM kb.entity_search s JOIN q ON s.tsv_en @@ quote_literal(q.lex)::tsquery "
            "WHERE s.entity_type = %s GROUP BY s.entity_ref, s.label ORDER BY lex DESC LIMIT %s",
            (phrase, phrase, LABEL_BONUS, etype, SEARCH_POOL))
        lex = {r["entity_ref"]: min(1.0, float(r["lex"])) for r in rows}
        labels = {r["entity_ref"]: r["label"] for r in rows}
        cos: dict[str, float] = {}
        h = hybrid.current()
        qv = h.qvec(phrase) if h is not None and self.model else None
        if qv is not None:
            refs, mat = self._vectors(etype)
            if mat is not None:
                import numpy as np
                s = mat @ qv
                top = np.argsort(-s)[:SEARCH_POOL]
                cos = {refs[i]: float(s[i]) for i in top}
        lex_floor, vec_floor = 0.5, float(hybrid.cfg("entity_min"))
        ranked = hybrid.fuse(lex, cos, lex_floor, vec_floor)[: max(1, min(limit, 40))]
        missing = [r for r, _ in ranked if r not in labels]
        if missing:
            for r in self.reader.bulk("SELECT entity_ref, label FROM kb.entity_search WHERE entity_ref = ANY(%s)",
                                      (missing,)):
                labels[r["entity_ref"]] = r["label"]
        out = []
        for ref, score in ranked:
            by = [w for w, ok in (("words", lex.get(ref, 0) >= lex_floor), ("meaning", cos.get(ref, -1) >= vec_floor)) if ok]
            out.append({"id": str(ref).partition(":")[2], "name": labels.get(ref, ""), "score": score,
                        "matched_by": "+".join(by)})
        return {"kind": kind, "join_on": joins, "meaning_search": qv is not None, "matches": out}


def with_matches(sql: str, matches: list[dict[str, Any]]) -> str:
    """The model's query with a ``matches(id, name, score, rank)`` table in front: a search and the query that uses
    its ids in one tool call instead of two (each call is a model step, about 5-7 s). Built as literals by sqlglot,
    so a name cannot break out of its string; the whole query is then checked as usual (check_sql)."""
    try:
        tree = sqlglot.parse_one((sql or "").strip().rstrip(";"), read="postgres")
    except sqlglot.errors.ParseError as e:
        raise SQLRefused(f"the query does not parse: {str(e).splitlines()[0][:200]}") from e
    if not isinstance(tree, ROOTS):
        raise SQLRefused("only a SELECT may run (UNION, INTERSECT, EXCEPT and WITH are fine)")
    if matches:
        rows = ", ".join("(" + ", ".join([exp.Literal.string(str(m["id"])).sql(), exp.Literal.string(str(m["name"])).sql(),
                                          str(float(m["score"])), str(i + 1)]) + ")" for i, m in enumerate(matches))
        body = f"SELECT * FROM (VALUES {rows}) AS v(id, name, score, rank)"
    else:  # no match: an empty table of the same shape, so the query still runs and says nothing matched
        body = "SELECT NULL::text AS id, NULL::text AS name, NULL::float AS score, NULL::int AS rank WHERE false"
    tree = tree.with_("matches", as_=body, dialect="postgres")
    ctes = tree.args["with"].expressions
    ctes.insert(0, ctes.pop())  # first, so the model's own WITH parts may read it
    return tree.sql(dialect="postgres")


# ------------------------------------------------------------------ the check

def check_sql(sql: str, allowed: set[str]) -> str:
    """The query, trimmed, if it may run; else SQLRefused with the reason (sent back to the model to fix)."""
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        raise SQLRefused("the query is empty")
    try:
        trees = sqlglot.parse(text, read="postgres")
    except sqlglot.errors.ParseError as e:
        raise SQLRefused(f"the query does not parse: {str(e).splitlines()[0][:200]}") from e
    trees = [t for t in trees if t is not None]
    if len(trees) != 1:
        raise SQLRefused("send exactly one statement")
    tree = trees[0]
    if not isinstance(tree, ROOTS):
        raise SQLRefused("only a SELECT may run (UNION, INTERSECT, EXCEPT and WITH are fine)")
    bad = next(iter(tree.find_all(*BLOCKED_NODES)), None)
    if bad is not None:
        raise SQLRefused(f"{type(bad).__name__.upper()} is not allowed: the query may only read")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    allowed_l = {a.lower() for a in allowed}
    for t in tree.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier):
            continue  # a function in FROM (generate_series, jsonb_array_elements): checked as a function below
        name = f"{t.db}.{t.name}".lower() if t.db else t.name.lower()
        if not t.db and name in ctes:
            continue
        if name not in allowed_l:
            hint = "name the schema (kb. or student.)" if not t.db else "use one of the views listed by knowledge.schema"
            raise SQLRefused(f"{name} is not a view you may read: {hint}")
    for f in tree.find_all(exp.Func):
        fname = (f.name if isinstance(f, exp.Anonymous) else f.sql_name()).lower()
        if fname.startswith(BLOCKED_PREFIXES):
            raise SQLRefused(f"the function {fname} is not allowed")
    return text


# ------------------------------------------------------------------ rows to facts

REF_COLUMNS = ("code", "course_code", "skill_id", "topic_id", "goal_id", "career_id", "track_id", "resource_id",
               "opportunity_id", "item_id", "faculty_id", "role_id")


def facts(columns: list[str], rows: list[dict[str, Any]], views: list[str]) -> list[dict[str, Any]]:
    """One fact per row, as "column: value" pairs; the source is the views the query read. An empty value is said
    as "(empty)", not left out: the model asked for the column, and a missing one reads as "not returned"."""
    ref_col = next((c for c in REF_COLUMNS if c in columns), None)
    source = ", ".join(views) or "knowledge base"
    out = []
    for r in rows[:FACT_ROWS]:
        parts = [f"{c}: {'(empty)' if r[c] in (None, '', [], {}) else _cut(_value(r[c]), VALUE_CHARS)}" for c in columns]
        out.append({"text": "; ".join(parts), "ref": str(r[ref_col]) if ref_col and r.get(ref_col) else None,
                    "type": "row", "flags": [], "personal": None, "source": source, "url": r.get("url") or None})
    return out


def views_read(sql: str) -> list[str]:
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except sqlglot.errors.ParseError:
        return []
    return sorted({f"{t.db}.{t.name}" for t in tree.find_all(exp.Table) if t.db and isinstance(t.this, exp.Identifier)})


def _value(v: Any) -> str:
    if isinstance(v, (dict, list)):
        return _json(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return format(v.normalize(), "f")
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _json(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str, separators=(", ", ": "))


def _cut(s: Any, n: int) -> str:
    s = re.sub(r"\s+", " ", str(s)).strip()
    return s if len(s) <= n else s[: n - 1] + "…"
