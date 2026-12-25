"""Lecture content for rubric building, read from the knowledge base in Postgres (TEACHBACK_DATABASE_DESIGN_updated.md).

    kb.nptel_lecture   one row per lecture: title, summary, summary_quality, key_concepts, video_url
    kb.nptel_course    one row per course: title, department, extra.skills_acquired
                       ([{skill, description, lectures: [1, 2, ...]}])

A rubric is built from the lecture's summary and key concepts (``source_kind = 'summary'``). The knowledge base holds
no transcripts, so a rubric is thinner than one built from a full lecture. A placeholder summary (``summary_quality
= 'placeholder'``), or one repeated word for word across the course's lectures, is filler: no rubric is built from
it. Every lecture-content read goes through ``lecture()``, so a transcript table can be added later without touching
the rubric builder.

The connection is ``KB_DATABASE_URL``, else ``DATABASE_URL`` (the same database as the teach-back tables). This
module only reads.
"""
import hashlib
import json
import os
import re
import threading

import psycopg
from psycopg.rows import dict_row

_lock = threading.RLock()
_conn: psycopg.Connection | None = None


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _list(x) -> list[str]:
    """key_concepts are a list; older ingests stored the string form of a Python list."""
    if isinstance(x, list):
        return [_clean(v) for v in x if _clean(v)]
    s = _clean(x)
    if s.startswith("[") and s.endswith("]"):
        found = re.findall(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"", s)
        return [_clean(a or b) for a, b in found if _clean(a or b)]
    return [s] if s else []


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:60]


def url() -> str:
    u = os.environ.get("KB_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not u:
        raise RuntimeError("set KB_DATABASE_URL or DATABASE_URL: lectures are read from kb.nptel_lecture")
    return u


def _rows(sql: str, args=()) -> list[dict]:
    global _conn
    with _lock:
        if _conn is None or _conn.closed:
            _conn = psycopg.connect(url(), autocommit=True, row_factory=dict_row)
        return _conn.execute(sql, args).fetchall()


def _lectures_of(skill: dict) -> set[int]:
    return {int(n) for n in (skill.get("lectures") or []) if str(n).strip().isdigit()}


def _skills(course_extra: dict, lecture_number: int) -> list[dict]:
    return [{"label": _clean(s.get("skill")), "description": _clean(s.get("description"))}
            for s in (course_extra or {}).get("skills_acquired") or []
            if isinstance(s, dict) and _clean(s.get("skill")) and lecture_number in _lectures_of(s)]


def lecture(course_id: str, lecture_number: int) -> dict:
    """Everything the rubric builder needs about one lecture. Raises KeyError for an unknown lecture."""
    rows = _rows(
        "SELECT l.course_id, l.lecture_number, l.title, l.summary, l.summary_quality, l.key_concepts, l.video_url, "
        "       c.title AS course_title, c.department, c.extra AS course_extra, "
        "       (SELECT count(*) FROM kb.nptel_lecture o WHERE o.course_id = l.course_id AND o.invalid_at IS NULL "
        "          AND o.summary = l.summary) AS same_summary "
        "  FROM kb.nptel_lecture l JOIN kb.nptel_course c ON c.course_id = l.course_id AND c.invalid_at IS NULL "
        " WHERE l.course_id = %s AND l.lecture_number = %s AND l.invalid_at IS NULL",
        (str(course_id), int(lecture_number)))
    if not rows:
        raise KeyError(f"lecture {course_id}:{lecture_number} is not in kb.nptel_lecture")
    r = rows[0]
    summary = _clean(r["summary"])
    filler = not summary or r["summary_quality"] == "placeholder" or r["same_summary"] > 1
    kind, text = (None, "") if filler else ("summary", summary)
    concepts = _list(r["key_concepts"])
    return {
        "course_id": str(r["course_id"]), "lecture_number": int(r["lecture_number"]),
        "course_title": _clean(r["course_title"]), "department": _clean(r["department"]),
        "lecture_title": _clean(r["title"]), "video_link": _clean(r["video_url"]),
        "summary": summary, "summary_is_filler": filler, "key_concepts": concepts,
        "skills": _skills(r["course_extra"], int(r["lecture_number"])),
        "source_kind": kind, "source_text": text,
        # no transcripts in the knowledge base (summary-only rubrics); kept so build reports keep their shape
        "transcript_words": 0, "transcript_truncated": False,
        # what the rubric was built from; a change triggers a rebuild
        "source_hash": hashlib.sha256(json.dumps([kind, text, concepts], ensure_ascii=False).encode()).hexdigest(),
    }


# titles that announce no single concept to explain (Postgres regex, word-bounded)
_NOT_TEACHABLE = (r"\m(introduction|introductory|overview|history|historical|welcome|course|syllabus|summary|recap|"
                  r"review|tutorial|assignment|quiz|lab session|demo)\M")


def pick(n: int, min_words: int = 60, min_concepts: int = 3) -> list[tuple[str, int]]:
    """A deterministic, varied sample: one lecture per department (largest departments first). Each has a
    non-filler summary of at least ``min_words`` words, at least ``min_concepts`` key concepts, at least one
    linked NPTEL skill (so it can update mastery), and a concept-teaching title (not an introduction, overview,
    recap or tutorial). Filtered in the database: only the chosen keys travel."""
    rows = _rows(
        "WITH l AS ("
        "  SELECT l.course_id, l.lecture_number, l.title, l.summary, l.key_concepts, c.department, c.extra, "
        "         count(*) OVER (PARTITION BY l.course_id, l.summary) AS same_summary, "
        "         count(*) OVER (PARTITION BY c.department) AS dept_size "
        "    FROM kb.nptel_lecture l JOIN kb.nptel_course c ON c.course_id = l.course_id AND c.invalid_at IS NULL "
        "   WHERE l.invalid_at IS NULL AND l.summary_quality = 'ok' AND l.lecture_number >= 2), "
        "ok AS ("
        "  SELECT * FROM l WHERE same_summary = 1 AND NOT (title ~* %s) "
        "     AND array_length(regexp_split_to_array(btrim(summary), '\\s+'), 1) >= %s "
        "     AND jsonb_typeof(key_concepts) = 'array' AND jsonb_array_length(key_concepts) >= %s "
        "     AND EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(extra -> 'skills_acquired') = "
        "                 'array' THEN extra -> 'skills_acquired' ELSE '[]'::jsonb END) s "
        "                 WHERE s -> 'lectures' @> to_jsonb(lecture_number))) "
        "SELECT course_id, lecture_number FROM ("
        "  SELECT DISTINCT ON (coalesce(nullif(department, ''), 'other')) course_id, lecture_number, dept_size, "
        "         coalesce(nullif(department, ''), 'other') AS dept "
        "    FROM ok ORDER BY coalesce(nullif(department, ''), 'other'), course_id, lecture_number) d "
        "ORDER BY dept_size DESC, dept LIMIT %s",
        (_NOT_TEACHABLE, min_words, min_concepts, n))
    return [(str(r["course_id"]), int(r["lecture_number"])) for r in rows]
