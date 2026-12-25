"""Per-student planning policy that the stages share: excluded subjects, material-only goals, per-goal weekly hours.

All three come from the student's own preferences and goals, with tunables in config/thresholds.yaml under
``recommender.student_policy`` (CLAUDE.md 5). Found by the S1 simulation (2026-11-28):

- **Excluded subjects.** "Never put maths in my plan" had no effect: the SDE goal requires ``sk_eng_math``, so
  calculus and probability items were planned every week. ``preferences.excluded_subjects`` (names from config:
  "mathematics" -> MTH courses + maths skills), ``excluded_skills`` and ``excluded_depts`` now remove those skills
  from the gap set (no material is generated for them) and bar matching electives from the semester plan. A course
  the student's programme requires is never barred: the degree stays on track.
- **Material-only goals.** A goal such as game design or video editing (a workbook goal, outside the degree) keeps
  the student's academics as they are: its skills add study material and practice to the weekly plan, but it never
  pulls courses into the semester plan.
- **Per-goal hours.** ``preferences.goal_hours`` ({"g_software_sde": 6, "t1:G17+creative:G10": 13}) gives each goal
  or group of goals its own weekly budget; one hours_per_week split by stream weight could not keep them apart.
"""
from __future__ import annotations

import re
from datetime import date
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import yaml

from .models import Goals, Preferences, is_compulsory_for

_THRESHOLDS = Path(__file__).resolve().parents[2] / "config" / "thresholds.yaml"


@lru_cache(maxsize=1)
def settings() -> dict[str, Any]:
    try:
        cfg = yaml.safe_load(_THRESHOLDS.read_text(encoding="utf-8")) or {}
    except OSError:
        return {}
    return ((cfg.get("recommender") or {}).get("student_policy")) or {}


# ---------------------------------------------------------------- excluded subjects
@dataclass(frozen=True)
class Exclusions:
    skills: frozenset[str] = frozenset()
    depts: frozenset[str] = frozenset()
    keywords: Optional[re.Pattern] = None
    allow_keywords: Optional[re.Pattern] = None   # titles that look excluded but are not (programming, algorithms)
    subjects: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.skills or self.depts or self.keywords)

    def title_excluded(self, title: Optional[str]) -> bool:
        t = title or ""
        if not t or self.keywords is None or not self.keywords.search(t):
            return False
        return not (self.allow_keywords is not None and self.allow_keywords.search(t))


def subject_aliases() -> dict[str, str]:
    """Words a student may use -> configured subject name ("maths", "math" -> "mathematics")."""
    out: dict[str, str] = {}
    for name, spec in (settings().get("exclusions", {}).get("subjects") or {}).items():
        out[name.lower()] = name
        for a in spec.get("aliases") or []:
            out[str(a).lower()] = name
    return out


def exclusions(prefs: Optional[Preferences]) -> Exclusions:
    if prefs is None:
        return Exclusions()
    subjects_cfg = settings().get("exclusions", {}).get("subjects") or {}
    aliases = subject_aliases()
    skills, depts, kws, allow = set(prefs.excluded_skills), {d.upper() for d in prefs.excluded_depts}, [], []
    names = []
    for s in prefs.excluded_subjects:
        name = aliases.get(str(s).lower().strip())
        spec = subjects_cfg.get(name) if name else None
        if not spec:
            continue
        names.append(name)
        skills |= set(spec.get("skills") or [])
        depts |= {d.upper() for d in spec.get("depts") or []}
        kws += list(spec.get("title_keywords") or [])
        allow += list(spec.get("allow_title_keywords") or [])
    rx = re.compile(r"\b(" + "|".join(kws) + r")", re.I) if kws else None
    arx = re.compile(r"\b(" + "|".join(allow) + r")", re.I) if allow else None
    return Exclusions(frozenset(skills), frozenset(depts), rx, arx, tuple(names))


def course_excluded(course: Any, ex: Exclusions, programme_id: Optional[str], skills_of_course: dict[str, Any]
                    ) -> Optional[str]:
    """Why an elective is barred for this student, or None. Never a course the programme requires."""
    if not ex or is_compulsory_for(course, programme_id):
        return None
    if ex.title_excluded(getattr(course, "title", "")):
        return "title"
    if course.dept and course.dept.upper() in ex.depts and not (ex.allow_keywords is not None and
                                                                 ex.allow_keywords.search(course.title or "")):
        return "department"
    taught = skills_of_course or {}
    if taught and ex.skills:
        total = sum(t.weight for t in taught.values()) or 1.0
        share = sum(t.weight for k, t in taught.items() if k in ex.skills) / total
        if share >= float(settings().get("exclusions", {}).get("course_skill_share", 0.5)):
            return "skills"
    return None


def excluded_courses(graph: Any, prefs: Optional[Preferences], programme_id: Optional[str]) -> dict[str, str]:
    """Course code -> reason, over the whole KB (electives only)."""
    ex = exclusions(prefs)
    if not ex:
        return {}
    out = {}
    for code, c in graph.courses.items():
        why = course_excluded(c, ex, programme_id, graph.course_skills(code))
        if why:
            out[code] = why
    return out


def filter_gap_set(gap_set: dict[str, Any], prefs: Optional[Preferences]) -> tuple[dict[str, Any], list[str]]:
    """The gap set without excluded skills: nothing is planned to close them."""
    ex = exclusions(prefs)
    if not ex.skills:
        return gap_set, []
    dropped = sorted(k for k in gap_set if k in ex.skills)
    return {k: v for k, v in gap_set.items() if k not in ex.skills}, dropped


# ---------------------------------------------------------------- material-only goals
def is_material_only(goal_profile: Any) -> bool:
    cfg = settings().get("material_only_goals") or {}
    if goal_profile is None:
        return False
    gid = goal_profile.id
    if gid in set(cfg.get("academic_ids") or []):
        return False
    if gid in set(cfg.get("ids") or []):
        return True
    return bool(set(goal_profile.tags or []) & set(cfg.get("tags") or []))


def material_only_instances(goals: Goals, graph: Any) -> set[str]:
    """Goal instance ids whose goal profile is material-only (they never pull courses into the semester plan)."""
    return {g.goal_id for g in goals.current() if is_material_only(graph.goal_profiles.get(g.profile_ref))}


# ---------------------------------------------------------------- per-goal hours
@dataclass
class GoalHours:
    goal_group: dict[str, str] = field(default_factory=dict)       # goal instance id -> group key
    group_minutes: dict[str, int] = field(default_factory=dict)    # group key -> minutes per week
    group_streams: dict[str, dict[str, float]] = field(default_factory=dict)  # group -> {stream: share}
    unmatched: list[str] = field(default_factory=list)              # keys naming no current goal


def graduation_date(profile: Any, duration_terms: int = 8) -> Optional[date]:
    """The end of the student's last term: ``terms_remaining`` (current term included) when the record has it, else
    the programme length less the terms already behind them."""
    from .terms import term_end_date, term_sequence
    try:
        r = profile.terms_remaining
        if not r:
            even = str(profile.current_term).upper().endswith("EVEN")
            r = duration_terms - (2 * (int(profile.current_year) - 1) + (1 if even else 0))
        seq = term_sequence(profile.current_term, max(1, int(r)))
        return term_end_date(seq[-1])
    except Exception:  # noqa: BLE001  an unusual term label: no horizon, no cap
        return None


def far_goal_factors(goals: Goals, profile: Any, today: date, duration_terms: int = 8,
                     tags_of: Any = None) -> dict[str, float]:
    """Goal streams whose every goal is due more than ``far_goal.years`` away get ``far_goal.share`` of their weekly
    time (CHE_MBA_Y1 B15: a first-year who switched to an MBA got 220 minutes a week of GRE prep). A goal with no
    target date is due at graduation: an MBA, a master's or a job comes after the degree. The student's own per-goal
    hours (preferences.goal_hours) override this, as they do every share. Only goals whose timing is set by an exam or
    an admission round (``far_goal.tags``: GATE's ``exam``, the management-education goals' ``global``) are capped:
    skills for a placement goal such as SDE are worth building from year one."""
    cfg = settings().get("far_goal") or {}
    if not cfg.get("enabled", True):
        return {}
    years, share = float(cfg.get("years", 2)), float(cfg.get("share", 0.3))
    timed = set(cfg.get("tags") or ["exam", "global"])
    grad = graduation_date(profile, duration_terms)
    streams = goals.streams()
    due: dict[str, list[Optional[date]]] = {}
    for g in goals.current():
        st = streams.get(g.goal_id)
        if st:
            if not (set(tags_of(g.profile_ref) if tags_of else []) & timed):
                due.setdefault(st, []).append(None)  # an untimed goal on the stream keeps the stream's full share
                continue
            td = g.target_date
            td = date.fromisoformat(td) if isinstance(td, str) else td
            due.setdefault(st, []).append(td or grad)
    out: dict[str, float] = {}
    for st, dates in due.items():
        if dates and all(d is not None and (d - today).days > years * 365 for d in dates):
            out[st] = share
    return out


def goal_hours(prefs: Optional[Preferences], goals: Goals) -> GoalHours:
    out = GoalHours()
    if prefs is None or not prefs.goal_hours:
        return out
    cur = goals.current()
    streams = goals.streams()
    for key, hours in prefs.goal_hours.items():
        refs = [r.strip() for r in str(key).split("+") if r.strip()]
        members = [g for g in cur if g.profile_ref in refs or g.goal_id in refs]
        if not members or hours is None or float(hours) < 0:
            out.unmatched.append(key)
            continue
        out.group_minutes[key] = int(round(float(hours) * 60))
        share: dict[str, float] = {}
        for g in members:
            out.goal_group[g.goal_id] = key
            st = streams.get(g.goal_id)
            share[st] = share.get(st, 0.0) + 1.0 / len(members)
        out.group_streams[key] = share
    return out
