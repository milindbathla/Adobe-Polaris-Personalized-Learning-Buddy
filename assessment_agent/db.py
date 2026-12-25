"""Read side of the assessment engine over Postgres (decision D33): the skill catalogue, the grounding chunks, the
seed problems and the shared student record.

Everything comes from the database the recommender reads, through its own store (PgStore.load_kb gives the engine
KB including the derived records, D30), so both engines see the same skills, goals and students. Nothing here
writes; assessment_agent/store.py owns the engine's own tables.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Optional

import psycopg
from psycopg.rows import dict_row

from . import catalog as CAT
from .knowledge_base import KnowledgeBase, load_chunks


def database_url(conninfo: Optional[str] = None) -> str:
    from backend.app.db.database import database_url as _default_db_url
    url = conninfo or os.getenv("ASSESSMENT_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not url:
        try:
            url = _default_db_url()
        except Exception:  # noqa: BLE001
            url = None
    if not url:
        raise RuntimeError("the assessment engine reads Postgres: set DATABASE_URL (or ASSESSMENT_DATABASE_URL)")
    return url


@dataclass
class Loaded:
    catalog: CAT.Catalog
    kb: KnowledgeBase
    engine_kb: Any


def load(conninfo: str, rec_store: Any = None) -> Loaded:
    """The catalogue and the grounding chunks. ``rec_store``: a PgStore to reuse (its derived-record cache)."""
    from recommendation_system.src.pg_store import PgStore

    store = rec_store or PgStore(conninfo)
    engine_kb = store.load_kb()
    with psycopg.connect(conninfo, row_factory=dict_row) as c:
        course_map = c.execute("SELECT course_code, skill_id, weight FROM kb.course_skill_mapping "
                               "WHERE invalid_at IS NULL ORDER BY course_code, weight DESC").fetchall()
        cat = CAT.Catalog.from_engine_kb(engine_kb, course_map)
        chunks, rep = load_chunks(c, cat, engine_kb)
    kb = KnowledgeBase(chunks, report=rep)
    return Loaded(cat, kb, engine_kb)


@dataclass
class StudentRecord:
    """The shared student record, as the assessment engine needs it."""
    student_id: str
    programme: Optional[str]
    department: Optional[str]
    year_of_study: Optional[int]
    current_term: Optional[str]
    cpi: Optional[float]
    goals: list[str]                                   # active goal profile ids, primary first
    mastery: dict[str, dict[str, Any]]                 # recommender mastery per skill
    completed: list[dict[str, Any]]                    # [{code, grade, term}]
    current_courses: list[str]
    quiz_scope: dict[str, int] = field(default_factory=dict)  # skill -> rank: the recommender's quiz_skills (D130)


def load_student(rec_store: Any, student_id: str,
                 quiz_skills: Optional[list[str]] = None) -> Optional[StudentRecord]:
    """None when the student is not in the shared record. ``quiz_skills``: the recommender's ordered quiz scope
    (RecommendationService.quiz_skills), when the host wired one."""
    try:
        st = rec_store.load_inputs(student_id)
    except FileNotFoundError:
        return None
    prof = st.profile
    prog = prof.programme_id or ""
    dept = prog.split("_", 1)[1] if "_" in prog else None
    # a "custom:" ref is the student's own short-term skill goal (D129), not a goal with a name or targets here
    goals = [g.profile_ref for g in st.goals.current() if not g.profile_ref.startswith("custom:")]
    mastery = {k: v.model_dump(mode="json") for k, v in st.mastery.skills.items()}
    return StudentRecord(student_id, prog or None, dept, prof.current_year, prof.current_term, prof.cpi, goals,
                         mastery, [c.model_dump(mode="json") for c in prof.completed_courses],
                         list(prof.current_courses),
                         {s: i for i, s in enumerate(quiz_skills or [])})
