"""Postgres persistence for the recommender: the same interface as JSONStore, over the tables of
backend/migrations/0001_kb_and_student.sql (CLAUDE.md section 3).

Mapping. Each KB entity is one table whose columns are the model's declared fields (complex values as jsonb);
fields a model does not declare live in ``extra`` and are merged back on read, so nothing is lost. List order
comes from ``ord``. A student's profile is the ``student.student`` row plus its ``student.course_record`` rows
(one per completed course, backlog and current registration); goals, preferences, mastery and plans are
``student.engine_doc`` documents. The calendar is not stored here: the Calendar Object owns it (D36); old
``part = 'calendar'`` rows are no longer read or written.

Writes. Rows are only touched when their content changes, so loading the same data twice changes nothing.
The history trigger keeps every earlier version in ``<table>_history`` and bumps ``version``. A row that
disappears from a full load gets ``invalid_at`` (never deleted). A row last written by an admin (``origin`` admin
or adminer) is not overwritten by a seed or ingest load: it is counted as a conflict and left as it is.

Derived records (D30). ``load_kb`` adds the goals, skills, topics and resources that src/kb_sources.py derives
from the goal workbooks, the placement tracks and the linked NPTEL lectures. They carry ``kb_source`` and
``write_kb`` skips them, so they are never copied into the engine tables. They are cached per store and rebuilt when
a source table changes (``kb_sources.fingerprint``).
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from .models import (Assessment, Competency, Content, Course, GoalProfile, Goals, Mastery, Minor, MinorGroup,
                     Opportunity, PlansFile, PracticeItem, Preferences, Profile, Programme, Resource, Rules, Skill,
                     SkillSet, Structure, Topic)
from . import kb_sources
from .graph import resolve_code
from .storage import KnowledgeBase, OverlayStore, StudentState, with_calendar

ADMIN_ORIGINS = ("admin", "adminer")
LOAD_ORIGINS = ("seed", "ingest")  # a load never overwrites an admin edit; an engine save always applies
_JSONB, _SCALAR = "jsonb", "scalar"


@dataclass(frozen=True)
class Entity:
    table: str
    model: type[BaseModel]
    key: str
    columns: dict[str, str]  # field -> _JSONB | _SCALAR (column name == field name)

    def to_row(self, item: BaseModel, ord_: int) -> dict[str, Any]:
        data = item.model_dump(mode="json")
        row = {f: data.get(f) for f in self.columns}
        row[self.key] = data[self.key]
        row["extra"] = {k: v for k, v in data.items() if k not in self.columns and k != self.key}
        row["ord"] = ord_
        return row

    def from_row(self, row: dict[str, Any]) -> BaseModel:
        data = dict(row.get("extra") or {})
        data[self.key] = row[self.key]
        for f in self.columns:
            data[f] = row[f]
        if self.model is Topic and data.get("prep_hours") is None and data.get("study_hours") is not None:
            # 0037 added prep_hours nullable; derive from study_hours for pre-backfill DBs without mutating Postgres
            from .kb_sources import prep_hours as _prep_hours
            data["prep_hours"] = _prep_hours(float(data["study_hours"]))
        return self.model.model_validate(data)


def _fields(model: type[BaseModel], key: str) -> dict[str, str]:
    out = {}
    for name, f in model.model_fields.items():
        if name == key:
            continue
        ann = str(f.annotation)
        complex_ = any(t in ann for t in ("list", "dict", "Any", "Slot", "Teach", "Requirement", "Cover"))
        out[name] = _JSONB if complex_ else _SCALAR
    return out


def _entity(table: str, model: type[BaseModel], key: str = "id") -> Entity:
    return Entity(table, model, key, _fields(model, key))


# KB entities in load order, with where each lives in the KnowledgeBase
KB_ENTITIES: list[tuple[Entity, str, str]] = [
    (_entity("kb.course", Course, "code"), "structure", "courses"),
    (_entity("kb.skill", Skill), "competency", "skills"),
    (_entity("kb.topic", Topic), "competency", "topics"),
    (_entity("kb.goal_profile", GoalProfile), "competency", "goal_profiles"),
    (_entity("kb.resource", Resource), "content", "resources"),
    (_entity("kb.practice_item", PracticeItem), "content", "practice_items"),
    (_entity("kb.assessment", Assessment), "content", "assessments"),
    (_entity("kb.opportunity", Opportunity), "content", "opportunities"),
]
PROGRAMME = _entity("kb.programme", Programme)
STUDENT_COLUMNS = ("programme_id", "current_year", "current_term", "cpi", "terms_remaining",
                   "remaining_slot_credits", "credit_cap_overrides")
STUDENT_JSONB = ("remaining_slot_credits", "credit_cap_overrides")
PROFILE_LISTS = ("completed_courses", "backlogs", "current_courses")
DOC_PARTS = {"goals": Goals, "mastery": Mastery, "preferences": Preferences, "plans": PlansFile, "skill_set": SkillSet}


@dataclass
class WriteCounts:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    invalidated: int = 0
    conflicts: int = 0
    by_table: dict[str, dict[str, int]] = field(default_factory=dict)

    def add(self, table: str, what: str, n: int = 1) -> None:
        setattr(self, what, getattr(self, what) + n)
        t = self.by_table.setdefault(table, {"inserted": 0, "updated": 0, "unchanged": 0, "invalidated": 0,
                                             "conflicts": 0})
        t[what] += n

    @property
    def changed(self) -> int:
        return self.inserted + self.updated + self.invalidated


def _q(table: str) -> str:
    sch, name = table.split(".")
    return f'{sch}."{name}"'


def _cols(names: Iterable[str]) -> str:
    return ", ".join(f'"{c}"' for c in names)


def _adapt(value: Any, kind: str) -> Any:
    return Jsonb(value) if kind == _JSONB or isinstance(value, (dict, list)) else value


def _canon(v: Any) -> str:
    return json.dumps(v, sort_keys=True, default=str)


class PgStore:
    """JSONStore's interface over Postgres. Thread-safe: one connection per thread."""

    calendar_source: Any = None   # the Calendar Object (D36)
    mastery_source: Any = None    # the assessment engine's tested mastery (D36)

    def __init__(self, conninfo: str, timezone: Optional[str] = None):
        self.conninfo = conninfo
        self.timezone = timezone or os.getenv("DB_TIMEZONE", "Asia/Kolkata")
        try:  # the global KB readers follow this store's database (C15)
            from backend.app.db.database import use_store_database
            use_store_database(conninfo)
        except ImportError:  # the recommender used without the backend package
            pass
        self._local = threading.local()
        self._all: list[psycopg.Connection] = []
        self._guard = threading.Lock()
        self._derived: Optional[tuple[tuple, kb_sources.Derived]] = None
        # the whole assembled KB, keyed by a one-query fingerprint of every table it is read from (_kb_fingerprint)
        self._kb_cache: Optional[tuple[tuple, KnowledgeBase]] = None
        self._kb_fp_sql: Optional[str] = None
        self._exists: dict[str, bool] = {}
        self._kb_lock = threading.Lock()

    # ------------------------------------------------------------------ connections
    def conn(self) -> psycopg.Connection:
        from .db_retry import connect_with_retry, track, usable
        c = getattr(self._local, "conn", None)
        if not usable(c):  # closed, or broken by a dropped connection (RC8): open a fresh one
            c = connect_with_retry(lambda: psycopg.connect(self.conninfo, autocommit=True, row_factory=dict_row))
            c.execute("SELECT set_config('TimeZone', %s, false)", (self.timezone,))  # timestamps keep the KB's offset
            self._local.conn = track(c)
            with self._guard:
                self._all.append(c)
        return c

    def close(self) -> None:
        with self._guard:
            for c in self._all:
                c.close()
            self._all.clear()

    # ------------------------------------------------------------------ knowledge base
    @staticmethod
    def _minors(c: Any) -> list[Minor]:
        """Minor templates from the minor ingest (kb.minor, kb.minor_group, kb.minor_course). A database without
        those tables has no minors loaded, which the planner and the buddy report as "not ingested" (C1)."""
        if c.execute("SELECT to_regclass('kb.minor_course') IS NOT NULL AS ok").fetchone()["ok"] is not True:
            return []
        groups: dict[tuple[str, int], dict[str, Any]] = {}
        for g in c.execute("SELECT minor_id, group_no, kind, n_required, credits_required FROM kb.minor_group "
                           "WHERE invalid_at IS NULL ORDER BY minor_id, ord, group_no"):
            groups[(g["minor_id"], g["group_no"])] = {"kind": g["kind"], "n_required": g["n_required"],
                                                       "credits_required": g["credits_required"], "slots": {}}
        for r in c.execute("SELECT minor_id, group_no, slot_no, course_code FROM kb.minor_course "
                           "WHERE invalid_at IS NULL ORDER BY minor_id, group_no, slot_no, option_no"):
            g = groups.get((r["minor_id"], r["group_no"]))
            if g is not None and r["course_code"]:
                g["slots"].setdefault(r["slot_no"], []).append(r["course_code"])
        out = []
        for m in c.execute("SELECT minor_id, title, dept_codes, credits_min, credits_max FROM kb.minor "
                           "WHERE invalid_at IS NULL ORDER BY ord, minor_id"):
            gs = [MinorGroup(kind=g["kind"], n_required=g["n_required"], credits_required=g["credits_required"],
                             slots=[g["slots"][k] for k in sorted(g["slots"])])
                  for (mid, _), g in sorted(groups.items()) if mid == m["minor_id"]]
            depts = m["dept_codes"] or []
            out.append(Minor(id=m["minor_id"], name=m["title"], dept=",".join(depts) if isinstance(depts, list)
                             else str(depts), groups=gs, min_credits=m["credits_min"] or 27,
                             max_credits=m["credits_max"] or m["credits_min"] or 36))
        return out

    BASE_TABLES = tuple(e.table for e, _, _ in KB_ENTITIES) + (PROGRAMME.table, "kb.rule_setting", "kb.minor",
                                                                 "kb.minor_group", "kb.minor_course")

    def _kb_fingerprint(self, c: psycopg.Connection) -> tuple:
        """One query over every base KB table (row count, sum of versions, invalidated rows: any insert, edit or
        invalidation moves it, the history trigger bumps ``version`` on raw edits too), plus the derived sources'
        fingerprint. Uncached, load_kb was ~36 sequential queries (13-20 s to a remote database) on every evidence
        write and replan (UPSC journey)."""
        if self._kb_fp_sql is None:
            parts = []
            for t in self.BASE_TABLES:
                schema, name = t.split(".", 1)
                cols = {r["column_name"] for r in c.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema = %s AND table_name = %s",
                    (schema, name))}
                if not cols:
                    continue
                ver = "coalesce(sum(version), 0)" if "version" in cols else "0"
                inv = "count(invalid_at)" if "invalid_at" in cols else "0"
                parts.append(f"(SELECT count(*) || ':' || {ver} || ':' || {inv} FROM {_q(t)})")
            self._kb_fp_sql = "SELECT " + ", ".join(f"{p} AS p{i}" for i, p in enumerate(parts)) if parts else ""
        base = tuple(c.execute(self._kb_fp_sql).fetchone().values()) if self._kb_fp_sql else ()
        return base + kb_sources.fingerprint(c, exists_cache=self._exists)

    def linked_lectures(self) -> list[dict[str, Any]]:
        """Every NPTEL lecture linked to a topic, whatever its score: a calendar block planned earlier can point at
        one the KB no longer keeps. Read only, for showing names and links."""
        c = self.conn()
        if c.execute("SELECT to_regclass('kb.nptel_topic_link') AS t").fetchone()["t"] is None:
            return []
        rows = c.execute(
            "SELECT l.course_id, l.lecture_number, l.title, l.video_url, n.title AS course_title "
            "  FROM kb.nptel_lecture l "
            "  JOIN kb.nptel_course n ON n.course_id = l.course_id AND n.invalid_at IS NULL "
            " WHERE l.invalid_at IS NULL AND EXISTS (SELECT 1 FROM kb.nptel_topic_link k "
            "       WHERE k.course_id = l.course_id AND k.lecture_number = l.lecture_number)").fetchall()
        return [{"id": f"nptel:{x['course_id']}#{x['lecture_number']}", "url": x["video_url"] or None,
                 "title": f"{x['course_title']} (NPTEL), lecture {x['lecture_number']}"
                          + (f": {x['title']}" if x["title"] else "")} for x in rows]

    def load_kb(self, copy: bool = True) -> KnowledgeBase:
        """The KB, assembled once per change: a call whose fingerprint matches the cached one returns a copy of it
        (callers may modify what they get). ``copy=False``: the cached KB itself, for a caller that only reads it;
        the copy takes 4-6 s, which every onboarding answer paid (the Aim screen's Done took 20-40 s)."""
        import copy as _copy

        c = self.conn()
        fp = self._kb_fingerprint(c)
        cached = self._kb_cache
        if cached is not None and cached[0] == fp:
            return _copy.deepcopy(cached[1]) if copy else cached[1]
        with self._kb_lock:
            kb = self._assemble_kb(c)
            self._kb_cache = (fp, _copy.deepcopy(kb))
        return kb

    def _assemble_kb(self, c: psycopg.Connection) -> KnowledgeBase:
        from .models import close_filled_fixed_slots
        parts: dict[str, dict[str, list[Any]]] = {"structure": {}, "competency": {}, "content": {}}
        for ent, part, attr in KB_ENTITIES:
            rows = c.execute(f"SELECT * FROM {_q(ent.table)} WHERE invalid_at IS NULL ORDER BY ord, "
                             f'"{ent.key}"').fetchall()
            parts[part][attr] = [ent.from_row(r).model_dump(mode="json") for r in rows]
        progs = c.execute(f"SELECT * FROM {_q(PROGRAMME.table)} WHERE invalid_at IS NULL ORDER BY ord, id").fetchall()
        prog = progs[0] if progs else None
        if prog is None or not parts["structure"]["courses"] and not parts["competency"]["skills"]:
            raise FileNotFoundError("KB not loaded: no programme / courses in the database (run the seed loader)")
        settings = {r["name"]: r["value"] for r in c.execute(
            "SELECT name, value FROM kb.rule_setting WHERE invalid_at IS NULL ORDER BY ord, name")}
        kb = KnowledgeBase(
            # every programme (D48 loads all UG templates); the engine picks the student's with programme_for()
            structure=Structure.model_validate({"programme": PROGRAMME.from_row(prog).model_dump(mode="json"),
                                                "programmes": [PROGRAMME.from_row(p).model_dump(mode="json")
                                                               for p in progs],
                                                **parts["structure"]}),
            competency=Competency.model_validate(parts["competency"]),
            content=Content.model_validate(parts["content"]),
            rules=Rules.model_validate(settings),
        )
        kb.structure.minors = self._minors(c)
        d = self._derived_for(c, kb)
        copy = lambda xs: [x.model_copy(deep=True) for x in xs]  # noqa: E731  (the cache stays untouched)
        kb.structure.courses += copy(d.courses)
        kb.competency.skills += copy(d.skills)
        kb.competency.topics += copy(d.topics)
        kb.competency.goal_profiles += copy(d.goal_profiles)
        kb.content.resources += copy(d.resources)
        kb.content.practice_items += copy(d.practice_items)
        kb.sources = d.report
        close_filled_fixed_slots(kb.structure)  # another programme's IC / ESO / SCHEME course is OE (UPSC C-01)
        return kb

    def _derived_for(self, c: psycopg.Connection, kb: KnowledgeBase) -> kb_sources.Derived:
        fp = kb_sources.fingerprint(c, exists_cache=self._exists) + (_canon([[x.code for x in kb.structure.courses],
                                                  [s.id for s in kb.competency.skills],
                                                  [t.id for t in kb.competency.topics],
                                                  [g.id for g in kb.competency.goal_profiles]]),)
        cached = self._derived
        if cached is not None and cached[0] == fp:
            return cached[1]
        d = kb_sources.derive(c, skills={s.id for s in kb.competency.skills},
                              topics={t.id for t in kb.competency.topics},
                              goals={g.id for g in kb.competency.goal_profiles},
                              resources={r.id for r in kb.content.resources},
                              practice={p.id for p in kb.content.practice_items},
                              content_topics=frozenset({cv.topic_id for r in kb.content.resources for cv in r.covers}
                                                       | {t for p in kb.content.practice_items for t in p.topic_ids}),
                              credit_unit_factor=kb.rules.rulebook.credit_unit_factor,
                              courses=frozenset(x.code for x in kb.structure.courses))
        self._derived = (fp, d)
        return d

    def write_kb(self, kb: KnowledgeBase, *, origin: str = "seed", run_id: Optional[int] = None,
                 source_type: str = "synthetic", full: bool = True, dry_run: bool = False) -> WriteCounts:
        """Upsert the whole KB. ``full``: rows missing from ``kb`` are invalidated. ``dry_run``: count only."""
        counts = WriteCounts()
        c = self.conn()
        with c.transaction(force_rollback=dry_run):
            for ent, part, attr in KB_ENTITIES:
                # derived records (kb_source, D30) live in their own partitions, never in the engine tables
                items = [x for x in getattr(getattr(kb, part), attr) if not getattr(x, "kb_source", None)]
                self._upsert(c, ent, [ent.to_row(x, i) for i, x in enumerate(items)], counts, origin=origin,
                             run_id=run_id, source_type=source_type, full=full)
            self._upsert(c, PROGRAMME, [PROGRAMME.to_row(kb.structure.programme, 0)], counts, origin=origin,
                         run_id=run_id, source_type=source_type, full=full)
            rules = kb.rules.model_dump(mode="json")
            setting = Entity("kb.rule_setting", BaseModel, "name", {"value": _JSONB})
            self._upsert(c, setting, [{"name": k, "value": v, "extra": {}, "ord": i}
                                      for i, (k, v) in enumerate(rules.items())],
                         counts, origin=origin, run_id=run_id, source_type=source_type, full=full)
        return counts

    def _upsert(self, c: psycopg.Connection, ent: Entity, rows: list[dict[str, Any]], counts: WriteCounts, *,
                origin: str, run_id: Optional[int], source_type: str, full: bool,
                where: Optional[tuple[str, Any] | dict[str, Any]] = None) -> None:
        """Insert / update / invalidate ``ent`` rows by key. ``where`` scopes a full load to one parent (e.g. one
        student's course records): a (column, value) pair, or a dict of them, all of which must hold. Keys may be
        tuples for composite keys (ent.key 'a,b')."""
        keys = ent.key.split(",")
        data_cols = list(ent.columns) + ["extra", "ord"]
        pairs = list(where.items()) if isinstance(where, dict) else [where] if where else []
        scope_sql = (" WHERE " + " AND ".join(f'"{col}" = %s' for col, _ in pairs)) if pairs else ""
        scope_args = [v for _, v in pairs]
        existing = {tuple(r[k] for k in keys): r for r in
                    c.execute(f"SELECT * FROM {_q(ent.table)}{scope_sql}", scope_args).fetchall()}
        seen = set()
        for row in rows:
            k = tuple(row[x] for x in keys)
            seen.add(k)
            old = existing.get(k)
            kinds = {**ent.columns, "extra": _JSONB, "ord": _SCALAR}
            if old is None:
                cols = keys + data_cols + ["origin", "source_type", "ingest_run_id", "ingested_at"]
                vals = [row[x] for x in keys] + [_adapt(row[x], kinds[x]) for x in data_cols] + [
                    origin, source_type, run_id]
                c.execute(f"INSERT INTO {_q(ent.table)} ({_cols(cols)}) VALUES "
                          f"({', '.join(['%s'] * (len(cols) - 1))}, now())", vals)
                counts.add(ent.table, "inserted")
                continue
            same = old["invalid_at"] is None and all(
                _canon(self._norm(ent, x, old[x])) == _canon(row[x]) for x in data_cols)
            if same:
                counts.add(ent.table, "unchanged")
                continue
            if old["origin"] in ADMIN_ORIGINS and origin in LOAD_ORIGINS:
                counts.add(ent.table, "conflicts")  # an admin edit wins over a re-load (S2 adds the queue)
                continue
            sets = ", ".join(f'"{x}" = %s' for x in data_cols)
            c.execute(f"UPDATE {_q(ent.table)} SET {sets}, invalid_at = NULL, origin = %s, source_type = %s, "
                      f"ingest_run_id = %s, ingested_at = now() WHERE "
                      + " AND ".join(f'"{x}" = %s' for x in keys),
                      [_adapt(row[x], kinds[x]) for x in data_cols] + [origin, source_type, run_id] + list(k))
            counts.add(ent.table, "updated")
        if full:
            for k, old in existing.items():
                if k in seen or old["invalid_at"] is not None:
                    continue
                if old["origin"] in ADMIN_ORIGINS and origin in LOAD_ORIGINS:
                    counts.add(ent.table, "conflicts")
                    continue
                c.execute(f"UPDATE {_q(ent.table)} SET invalid_at = now(), origin = %s, ingest_run_id = %s WHERE "
                          + " AND ".join(f'"{x}" = %s' for x in keys), [origin, run_id] + list(k))
                counts.add(ent.table, "invalidated")

    @staticmethod
    def _norm(ent: Entity, col: str, value: Any) -> Any:
        """A DB value in the JSON form the model dump uses (dates and timestamps as ISO strings)."""
        return value.isoformat() if hasattr(value, "isoformat") else value

    # ------------------------------------------------------------------ students
    def list_students(self) -> list[str]:
        return [r["student_id"] for r in self.conn().execute(
            "SELECT student_id FROM student.student WHERE invalid_at IS NULL ORDER BY student_id")]

    def _profile(self, c: psycopg.Connection, sid: str) -> Optional[Profile]:
        s = c.execute("SELECT * FROM student.student WHERE student_id = %s AND invalid_at IS NULL", (sid,)).fetchone()
        if s is None:
            return None
        data = dict(s["extra"] or {})
        data.update({"student_id": sid, **{k: s[k] for k in STUDENT_COLUMNS}})
        recs = c.execute("SELECT * FROM student.course_record WHERE student_id = %s AND invalid_at IS NULL "
                         "ORDER BY ord, code", (sid,)).fetchall()
        # evidence_strength travels with a record only when it is not the default ('graded'), so a later engine save
        # keeps a self-declared row self-declared, and seed students read back exactly as their JSON
        def es(r: dict[str, Any]) -> dict[str, Any]:
            keep = r.get("evidence_strength", "graded") != "graded"
            return {"evidence_strength": r["evidence_strength"]} if keep else {}
        data["completed_courses"] = [{**(r["extra"] or {}), **es(r), "code": r["code"], "grade": r["grade"],
                                      "term": r["term"]} for r in recs if r["status"] == "completed"]
        data["backlogs"] = [{**(r["extra"] or {}), **es(r), "code": r["code"], "failed_term": r["term"]}
                            for r in recs if r["status"] == "backlog"]
        data["current_courses"] = [r["code"] for r in recs if r["status"] == "current"]
        return Profile.model_validate(data)

    def _respell_records(self, c: psycopg.Connection, prof: Profile) -> Profile:
        """The engines' view of a record: a course code the KB lacks is read as its other spelling there (D115). The
        stored row keeps what was written until the student's record is next saved."""
        used = {x.code for x in prof.completed_courses} | {x.code for x in prof.backlogs} | set(prof.current_courses)
        if not used - {r["code"] for r in c.execute("SELECT code FROM kb.course WHERE invalid_at IS NULL")}:
            return prof
        if self._kb_cache is None:
            try:
                self.load_kb()
            except FileNotFoundError:
                return prof
        known = {x.code for x in self._kb_cache[1].structure.courses}  # read only; derived courses count too
        for name in ("completed_courses", "backlogs"):
            rows: dict[str, Any] = {}
            for x in getattr(prof, name):
                code = resolve_code(x.code, known)
                if code not in rows or x.code == code:  # a row already spelled right wins
                    rows[code] = x.model_copy(update={"code": code})
            setattr(prof, name, list(rows.values()))
        prof.current_courses = list(dict.fromkeys(resolve_code(x, known) for x in prof.current_courses))
        return prof

    def load_inputs(self, student_id: str) -> StudentState:
        c = self.conn()
        prof = self._profile(c, student_id)
        if prof is None:
            raise FileNotFoundError(f"profile missing for student {student_id}")
        prof = self._respell_records(c, prof)
        docs = {r["part"]: r["doc"] for r in c.execute(
            "SELECT part, doc FROM student.engine_doc WHERE student_id = %s AND invalid_at IS NULL", (student_id,))}
        base = {"student_id": student_id}
        return StudentState(
            profile=prof,
            goals=Goals.model_validate(docs.get("goals", base)),
            mastery=Mastery.model_validate(docs.get("mastery", base)),
            preferences=Preferences.model_validate(docs.get("preferences", base)),
            plans=PlansFile.model_validate(docs.get("plans", base)),
            calendar=None,
            skill_set=SkillSet.model_validate(docs.get("skill_set", base)),
        )

    def load_student(self, student_id: str) -> StudentState:
        return with_calendar(self.load_inputs(student_id), self.calendar_source, student_id, self.mastery_source)

    def load_goals(self, student_id: str) -> Optional[Goals]:
        r = self.conn().execute("SELECT doc FROM student.engine_doc WHERE student_id = %s AND part = 'goals' AND "
                                "invalid_at IS NULL", (student_id,)).fetchone()
        return None if r is None else Goals.model_validate(r["doc"])

    def overlay(self) -> OverlayStore:
        return OverlayStore(self)

    # -- writes (engine saves: origin 'engine' is not an admin origin, so it never blocks or is blocked)
    def save_profile(self, student_id: str, profile: Profile, *, origin: str = "engine",
                     run_id: Optional[int] = None, source_type: str = "synthetic",
                     counts: Optional[WriteCounts] = None) -> WriteCounts:
        counts = counts or WriteCounts()
        c = self.conn()
        data = profile.model_dump(mode="json")
        student = Entity("student.student", Profile, "student_id",
                         {k: (_JSONB if k in STUDENT_JSONB else _SCALAR) for k in STUDENT_COLUMNS})
        row = {k: data.get(k) for k in STUDENT_COLUMNS}
        row.update(student_id=student_id, ord=0,
                   extra={k: v for k, v in data.items() if k not in STUDENT_COLUMNS + PROFILE_LISTS + ("student_id",)})
        rec = Entity("student.course_record", Profile, "student_id,status,code,term",
                     {"grade": _SCALAR, "evidence_strength": _SCALAR})
        recs: list[dict[str, Any]] = []
        # evidence_strength is a column (PS 2.2: graded vs self-declared), not an extra field
        for i, x in enumerate(data.get("completed_courses", [])):
            recs.append({"student_id": student_id, "status": "completed", "code": x["code"], "term": x.get("term", ""),
                         "grade": x.get("grade", ""), "ord": i,
                         "evidence_strength": x.get("evidence_strength") or "graded",
                         "extra": {k: v for k, v in x.items() if k not in ("code", "term", "grade",
                                                                            "evidence_strength")}})
        for i, x in enumerate(data.get("backlogs", [])):
            recs.append({"student_id": student_id, "status": "backlog", "code": x["code"],
                         "term": x.get("failed_term", ""), "grade": "", "ord": i,
                         "evidence_strength": x.get("evidence_strength") or "graded",
                         "extra": {k: v for k, v in x.items() if k not in ("code", "failed_term",
                                                                            "evidence_strength")}})
        for i, code in enumerate(data.get("current_courses", [])):
            recs.append({"student_id": student_id, "status": "current", "code": code, "term": "", "grade": "",
                         # a course being taken has no grade yet: it is the student's (or the sheet's) word that
                         # they are enrolled, not graded evidence (PS 2.2)
                         "ord": i, "evidence_strength": "self_declared", "extra": {}})
        with c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (student_id,))
            self._upsert(c, student, [row], counts, origin=origin, run_id=run_id, source_type=source_type,
                         full=False)
            self._upsert(c, rec, recs, counts, origin=origin, run_id=run_id, source_type=source_type, full=True,
                         where=("student_id", student_id))
        return counts

    def _save_doc(self, student_id: str, part: str, value: Any, *, origin: str = "engine",
                  run_id: Optional[int] = None, counts: Optional[WriteCounts] = None) -> WriteCounts:
        counts = counts or WriteCounts()
        doc = value.model_dump(mode="json") if isinstance(value, BaseModel) else json.loads(json.dumps(value,
                                                                                                         default=str))
        c = self.conn()
        with c.transaction():
            old = c.execute("SELECT doc, origin, invalid_at FROM student.engine_doc WHERE student_id = %s AND "
                            "part = %s FOR UPDATE", (student_id, part)).fetchone()
            if old is None:
                c.execute("INSERT INTO student.engine_doc (student_id, part, doc, origin, ingest_run_id) "
                          "VALUES (%s, %s, %s, %s, %s)", (student_id, part, Jsonb(doc), origin, run_id))
                counts.add("student.engine_doc", "inserted")
            elif old["invalid_at"] is None and _canon(old["doc"]) == _canon(doc):
                counts.add("student.engine_doc", "unchanged")
            elif old["origin"] in ADMIN_ORIGINS and origin in LOAD_ORIGINS:
                counts.add("student.engine_doc", "conflicts")
            else:
                c.execute("UPDATE student.engine_doc SET doc = %s, origin = %s, ingest_run_id = %s, invalid_at = NULL "
                          "WHERE student_id = %s AND part = %s", (Jsonb(doc), origin, run_id, student_id, part))
                counts.add("student.engine_doc", "updated")
        return counts

    # ------------------------------------------------------------------ weekly blocks (D79)
    def weekly_sources(self):
        """Practice-set counts per course (kb.source_question by course_ref) and the goal resources by track."""
        from .weekly_blocks import WeeklySources
        c = self.conn()
        src = WeeklySources()
        src.practice_questions = {r["course_ref"]: int(r["n"]) for r in c.execute(
            "SELECT course_ref, count(*) AS n FROM kb.source_question WHERE invalid_at IS NULL AND course_ref IS NOT "
            "NULL AND coalesce(question_text, '') <> '' GROUP BY course_ref")}
        for r in c.execute("SELECT resource_id, name, resource_type, track_id, url, match_text FROM "
                           "kb.placement_resource WHERE invalid_at IS NULL ORDER BY track_id, ord, resource_id"):
            src.goal_resources[r["resource_id"]] = dict(r)
            src.by_track.setdefault(r["track_id"], []).append(r["resource_id"])
        src.track_family = {r["track_id"]: r["family_id"] for r in c.execute(
            "SELECT track_id, family_id FROM kb.placement_role_track WHERE invalid_at IS NULL")}
        return src

    def practice_signals(self, student_id: str) -> dict[str, Any]:
        """Per-course practice outcomes (an ordering signal, never mastery evidence; D79)."""
        r = self.conn().execute("SELECT doc FROM student.engine_doc WHERE student_id = %s AND part = "
                                "'practice_signals' AND invalid_at IS NULL", (student_id,)).fetchone()
        return dict(r["doc"]) if r else {}

    def save_practice_signal(self, student_id: str, course_code: str, signal: dict[str, Any]) -> dict[str, Any]:
        doc = {**self.practice_signals(student_id), course_code: signal}
        self._save_doc(student_id, "practice_signals", doc)
        return doc

    def save_preferences(self, student_id: str, preferences: Preferences) -> None:
        self._save_doc(student_id, "preferences", preferences)

    def save_plans(self, student_id: str, plans: PlansFile) -> None:
        self._save_doc(student_id, "plans", plans)

    def save_goals(self, student_id: str, goals: Goals) -> None:
        self._save_doc(student_id, "goals", goals)

    def save_mastery(self, student_id: str, mastery: Mastery) -> None:
        self._save_doc(student_id, "mastery", mastery)

    def save_skill_set(self, student_id: str, skill_set: SkillSet) -> None:
        self._save_doc(student_id, "skill_set", skill_set)

    def write_student(self, st: StudentState, *, origin: str = "seed", run_id: Optional[int] = None,
                      source_type: str = "synthetic") -> WriteCounts:
        """Load a whole student (seed / ingest)."""
        sid = st.profile.student_id
        counts = self.save_profile(sid, st.profile, origin=origin, run_id=run_id, source_type=source_type)
        for part in ("goals", "mastery", "preferences", "plans", "skill_set"):
            if getattr(st, part) is not None:
                self._save_doc(sid, part, getattr(st, part), origin=origin, run_id=run_id, counts=counts)
        return counts  # a seed's calendar goes to the Calendar Object, never here (D36)

