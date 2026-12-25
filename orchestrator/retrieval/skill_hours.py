"""Skill-to-hours (V2, docs/ARCHITECTURE_V2.md): how many hours of lecture video build a skill.

    hours(skill) = SUM(duration_s * coverage_weight) / 3600      over the lectures mapped to the skill

The mapping is kb.nptel_lecture_skill (built by voice_learn/teachback/skills.py, no model calls), read through
kb.v_lecture_skill_hours (migration 0035). Deterministic, no LLM:

- one row per (lecture, skill): the table's primary key already ensures it, and the query keeps the highest weight
  per lecture (DISTINCT ON) in case a later view joins a second mapping source;
- mappings below ``retrieval.skill_hours.min_weight`` are not counted (a weak embedding match is not study time);
- a lecture with no length falls back to its course's ``video_hours / total_lectures`` and is counted as estimated;
- every result carries its provenance: lectures counted, lectures estimated, mapping sources, contributing courses.

``hours_for`` is the function other components call (the goal-gap card uses it); the chat tool wraps it.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from . import config

DEFAULTS = {"min_weight": 0.2, "top_courses": 3}


def cfg(key: str) -> Any:
    try:
        return config.get(f"skill_hours.{key}")
    except Exception:  # noqa: BLE001
        return DEFAULTS[key]


@dataclass
class SkillHours:
    skill_id: str
    hours: float
    lectures: int
    estimated_lectures: int
    courses: list[dict[str, Any]] = field(default_factory=list)   # [{course_id, title, hours, lectures}]
    sources: list[str] = field(default_factory=list)              # mapping_source values that contributed
    label: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        return {"skill_id": self.skill_id, "hours": round(self.hours, 2), "lectures": self.lectures,
                "estimated_lectures": self.estimated_lectures, "courses": self.courses, "sources": self.sources,
                "label": self.label}


SQL = """
WITH m AS (
    SELECT DISTINCT ON (skill_id, course_id, lecture_number)
           skill_id, course_id, lecture_number, coverage_weight, mapping_source, nptel_skill_label, duration_s,
           course_title, video_hours, total_lectures
    FROM kb.v_lecture_skill_hours
    WHERE skill_id = ANY(%(ids)s) AND coverage_weight >= %(min_w)s
    ORDER BY skill_id, course_id, lecture_number, coverage_weight DESC
), d AS (
    SELECT m.*,
           CASE WHEN coalesce(duration_s, 0) > 0 THEN duration_s::float8
                WHEN coalesce(video_hours, 0) > 0 AND coalesce(total_lectures, 0) > 0
                     THEN video_hours * 3600.0 / total_lectures END AS dur,
           coalesce(duration_s, 0) <= 0 AS estimated
    FROM m
)
SELECT skill_id, course_id, max(course_title) AS course_title, max(video_hours) AS video_hours,
       sum(dur * coverage_weight) / 3600.0 AS hours, count(*) AS lectures,
       sum(estimated::int) AS estimated_lectures, array_agg(DISTINCT mapping_source) AS sources,
       max(nptel_skill_label) AS label
FROM d WHERE dur IS NOT NULL
GROUP BY skill_id, course_id
"""


def combine(rows: Sequence[dict[str, Any]], top_courses: Optional[int] = None) -> dict[str, SkillHours]:
    """Per (skill, course) sums -> one SkillHours per skill, biggest contributing courses first."""
    top = int(cfg("top_courses") if top_courses is None else top_courses)
    out: dict[str, SkillHours] = {}
    per: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        sid = str(r["skill_id"])
        s = out.setdefault(sid, SkillHours(skill_id=sid, hours=0.0, lectures=0, estimated_lectures=0,
                                           label=r.get("label")))
        s.hours += float(r["hours"] or 0)
        s.lectures += int(r["lectures"] or 0)
        s.estimated_lectures += int(r["estimated_lectures"] or 0)
        s.sources = sorted(set(s.sources) | {x for x in (r.get("sources") or []) if x})
        per[sid].append({"course_id": r["course_id"], "title": r.get("course_title"),
                         "hours": round(float(r["hours"] or 0), 2), "lectures": int(r["lectures"] or 0),
                         "video_hours": r.get("video_hours")})
    for sid, s in out.items():
        s.courses = sorted(per[sid], key=lambda c: -c["hours"])[:top]
    return out


def hours_for(reader: Any, skill_ids: Sequence[str], min_weight: Optional[float] = None) -> dict[str, SkillHours]:
    """Hours per skill from the KB. Skills with no counted lecture are absent from the result."""
    if not skill_ids:
        return {}
    mw = float(cfg("min_weight") if min_weight is None else min_weight)
    rows, _ = reader.rows(SQL, {"ids": list(skill_ids), "min_w": mw})
    return combine(rows)


UNION_SQL = """
WITH m AS (
    SELECT course_id, lecture_number, max(coverage_weight) AS w, max(duration_s) AS duration_s,
           max(video_hours) AS video_hours, max(total_lectures) AS total_lectures
    FROM kb.v_lecture_skill_hours
    WHERE skill_id = ANY(%(ids)s) AND coverage_weight >= %(min_w)s
    GROUP BY course_id, lecture_number
)
SELECT coalesce(sum(w * CASE WHEN coalesce(duration_s, 0) > 0 THEN duration_s::float8
                             WHEN coalesce(video_hours, 0) > 0 AND coalesce(total_lectures, 0) > 0
                             THEN video_hours * 3600.0 / total_lectures END) / 3600.0, 0) AS hours,
       count(*) AS lectures
FROM m
"""


def union_hours(reader: Any, skill_ids: Sequence[str], min_weight: Optional[float] = None) -> tuple[float, int]:
    """Hours for a set of skills together, each lecture counted once (its largest coverage weight among the
    skills). Summing hours_for() per skill counts a lecture that builds two of them twice."""
    if not skill_ids:
        return 0.0, 0
    mw = float(cfg("min_weight") if min_weight is None else min_weight)
    rows, _ = reader.rows(UNION_SQL, {"ids": list(skill_ids), "min_w": mw})
    return (float(rows[0]["hours"] or 0), int(rows[0]["lectures"] or 0)) if rows else (0.0, 0)


def mapping_built(reader: Any) -> bool:
    try:
        rows, _ = reader.rows("SELECT 1 AS one FROM kb.v_lecture_skill_hours LIMIT 1", ())
        return bool(rows)
    except Exception:  # noqa: BLE001  view missing (migration 0035 not applied)
        return False
