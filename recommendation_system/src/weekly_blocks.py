"""The weekly plan's study blocks (D79). A weekly block is one of:

  1. revision      a study block for an ongoing course (registered or backlog). Nothing is recommended in it: the
                   student revises the course's own material.
  2. media/practice open-source material (kb.resource) on an ongoing course's topics, and on any topic the student
                   just failed in a quiz (remediation); ``practice`` here is an open exercise set (resource format
                   PRACTICE). Reading + practice on one topic may be paired, never required.
  3. practice      a practice set for an ongoing course, sampled from kb.source_question by course_ref when the
                   student opens it (workbook.start_practice). It never counts towards mastery.
  4. goal_resource / goal_practice
                   the goal's resources: kb.placement_resource for the goal's track, else the track family's, else
                   open material (kb.resource) on the goal's gap topics.
  (5. the monthly capstone project lives in the Assignments tab, not in the week.)

Quizzes are not weekly blocks: the recommender suggests them (``quiz_suggestions``) and an accepted quiz is a fixed
calendar event the next replan works around.

In a vacation (no ongoing course) the week is the goal's: goal resources, open material on goal gap topics, and
revision of completed courses that teach the goal's skills.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import yaml

from .candidates import MEDIA_FORMATS, Candidate, CandidateContext, _make, _topic_gains
from .models import GOAL_STREAMS

_THRESHOLDS = Path(__file__).resolve().parents[2] / "config" / "thresholds.yaml"
TRACK_REF = re.compile(r"^track:([A-Za-z0-9_-]+)$")
# placement resource types a student works through (active); the rest are read (books, primers, courses)
ACTIVE_GOAL_TYPES = frozenset({"question_bank", "problem_set", "practice_platform", "practice_format", "case_book"})
PSET_PREFIX, REV_PREFIX = "pset:", "rev:"


@lru_cache(maxsize=1)
def block_settings() -> dict[str, Any]:
    """``recommender.weekly.blocks`` from config/thresholds.yaml (CLAUDE.md 5)."""
    defaults = {"revision_minutes": 45, "revision_per_course": 2, "practice_set_minutes": 30,
                "practice_sets_per_course": 2, "practice_set_questions": 6, "min_questions": 5,
                "goal_resource_minutes": 45, "require_practice_pair": False, "quiz_suggestions_max": 3,
                "quiz_suggest_within_days": 14}
    try:
        cfg = yaml.safe_load(_THRESHOLDS.read_text(encoding="utf-8")) or {}
    except OSError:
        return defaults
    return {**defaults, **(((cfg.get("recommender") or {}).get("weekly") or {}).get("blocks") or {})}


@dataclass
class WeeklySources:
    """KB data the weekly blocks draw from that the engine KB does not carry (read once per engine load)."""
    practice_questions: dict[str, int] = field(default_factory=dict)       # course_ref -> questions available
    goal_resources: dict[str, dict[str, Any]] = field(default_factory=dict)  # resource_id -> row
    by_track: dict[str, list[str]] = field(default_factory=dict)            # track_id -> resource ids
    track_family: dict[str, str] = field(default_factory=dict)              # track_id -> family_id

    def has_practice(self, code: str) -> bool:
        return self.practice_questions.get(code, 0) >= int(block_settings()["min_questions"])

    def for_track(self, track_id: str) -> tuple[list[str], str]:
        """(resource ids, how they were found): the track's own, else its family's."""
        own = self.by_track.get(track_id) or []
        if own:
            return list(own), "TRACK"
        fam = self.track_family.get(track_id)
        if fam:
            out = [r for t, f in sorted(self.track_family.items()) if f == fam and t != track_id
                   for r in self.by_track.get(t, [])]
            if out:
                return out, "TRACK_FAMILY"
        return [], ""


def ongoing_codes(ctx: CandidateContext) -> list[str]:
    """Registered courses plus backlogs (a backlog counts as ongoing)."""
    return [c for c in dict.fromkeys([*ctx.profile.current_courses, *sorted(ctx.profile.backlog_codes)])
            if c in ctx.graph.courses]


def _sources(ctx: CandidateContext) -> WeeklySources:
    return getattr(ctx.graph, "weekly_sources", None) or WeeklySources()


def _course_block(ctx: CandidateContext, *, gen: str, kind: str, ref_id: str, title: str, minutes: int, fmt: str,
                  code: str, topic_ids: list[str], rules: list[str], quality: float = 0.7) -> Candidate:
    """A block for an ongoing course. It is there because the student takes the course, not because of a goal gap:
    the trace is the course stream (BACKLOG for a backlog, else GRADUATION) and the course's primary skill."""
    g = ctx.graph
    skills = sorted(g.course_skills(code))
    gains = {s: round(ctx.gap_set[s].raw_gap * 0.1, 6) for s in skills if s in ctx.gap_set}
    skill = g.primary_skill(code) or (skills[0] if skills else "untracked")
    stream = "BACKLOG" if code in ctx.profile.backlog_codes else "GRADUATION"
    return Candidate(cand_id=f"{gen}:{ref_id}", kind=kind, ref_id=ref_id, title=title, stream=stream,
                     minutes=int(minutes), format=fmt, difficulty=3, topic_ids=list(topic_ids), skill_ids=skills,
                     gains=gains or {skill: 0.01}, generator=gen, goal_id=f"STREAM_{stream}", gap_skill=skill,
                     rule_ids=sorted({*rules, f"COURSE:{code}"}), quality=quality)


# --------------------------------------------------------------------------
# B1 revision / B3 practice sets (ongoing courses)
# --------------------------------------------------------------------------
def b1_revision(ctx: CandidateContext) -> list[Candidate]:
    cfg, g, out = block_settings(), ctx.graph, []
    for code in ongoing_codes(ctx):
        title = getattr(g.courses[code], "title", "") or code
        for i in range(1, int(cfg["revision_per_course"]) + 1):
            out.append(_course_block(ctx, gen="B1", kind="revision", ref_id=f"{REV_PREFIX}{code}:{i}",
                                     title=f"Revision: {code} {title}", minutes=int(cfg["revision_minutes"]),
                                     fmt="STUDY", code=code, topic_ids=[], rules=["COURSE_REVISION"]))
    return out


def b3_practice_sets(ctx: CandidateContext) -> list[Candidate]:
    cfg, g, src, out = block_settings(), ctx.graph, _sources(ctx), []
    for code in ongoing_codes(ctx):
        if not src.has_practice(code):
            continue
        title = getattr(g.courses[code], "title", "") or code
        for i in range(1, int(cfg["practice_sets_per_course"]) + 1):
            out.append(_course_block(ctx, gen="B3", kind="practice", ref_id=f"{PSET_PREFIX}{code}:{i}",
                                     title=f"Practice set: {code} {title}", minutes=int(cfg["practice_set_minutes"]),
                                     fmt="PRACTICE_SET", code=code, topic_ids=list(g.topics_by_course.get(code, [])),
                                     rules=["COURSE_PRACTICE_SET", "NOT_MASTERY_EVIDENCE"], quality=0.75))
    return out


# --------------------------------------------------------------------------
# B2 open material on ongoing-course topics (and goal gap topics: the goal fallback)
# --------------------------------------------------------------------------
def _goal_gap_topics(ctx: CandidateContext) -> set[str]:
    out: set[str] = set()
    for k in ctx.gap_set:
        e = ctx.gap_set[k]
        if any(c.stream in GOAL_STREAMS for c in e.contributions):
            out.update(t for t, _ in ctx.graph.topics_by_skill.get(k, []))
    return out


def b2_open_material(ctx: CandidateContext) -> list[Candidate]:
    g = ctx.graph
    cap = ctx.preferences.max_item_minutes or ctx.rules.max_item_minutes
    course_topic = {t: code for code in ongoing_codes(ctx) for t in g.topics_by_course.get(code, [])}
    goal_topics = _goal_gap_topics(ctx)
    out: list[Candidate] = []
    for rid in sorted(g.resources):
        r = g.resources[rid]
        if r.format == "PRACTICE":
            kind = "practice"
        elif r.format in MEDIA_FORMATS and r.duration_min <= cap:
            kind = "media"
        else:
            continue
        tids = [c.topic_id for c in r.covers]
        failed = [c for c in r.covers if ctx.recent_fail(c.topic_id)]
        goal_cov = [c for c in r.covers if c.topic_id in goal_topics] or failed
        if goal_cov:  # a gap on the goal (the goal-resource fallback) or a topic just failed (remediation)
            gains: dict[str, float] = {}
            for c in goal_cov:
                for s, v in _topic_gains(ctx, c.topic_id, c.depth, kind).items():
                    gains[s] = max(gains.get(s, 0.0), v)
            cand = _make(ctx, gen="B2", kind=kind, ref_id=rid, title=r.title, minutes=r.duration_min, fmt=r.format,
                         difficulty=r.difficulty, topic_ids=tids, skill_ids=sorted(gains), gains=gains,
                         rule_ids=["GOAL_OPEN_MATERIAL"], quality=r.quality,
                         is_intro=r.intro or any(g.topics[c.topic_id].intro for c in goal_cov))
            if cand is not None and (cand.stream in GOAL_STREAMS or failed):
                out.append(cand)
                continue
        code = next((course_topic[t] for t in tids if t in course_topic), None)
        if code is not None:
            out.append(_course_block(ctx, gen="B2", kind=kind, ref_id=rid, title=r.title, minutes=r.duration_min,
                                     fmt=r.format, code=code, topic_ids=tids, rules=["COURSE_OPEN_MATERIAL"],
                                     quality=r.quality))
    return out


# --------------------------------------------------------------------------
# B4 goal resources (placement_resource for the goal's track, else the family's)
# --------------------------------------------------------------------------
def b4_goal_resources(ctx: CandidateContext) -> list[Candidate]:
    cfg, src, g = block_settings(), _sources(ctx), ctx.graph
    streams = ctx.goals.streams()
    out, seen = [], set()
    for goal in ctx.goals.current():
        m = TRACK_REF.match(goal.profile_ref or "")
        if not m:
            continue
        ids, how = src.for_track(m.group(1))
        gp = g.goal_profiles.get(goal.profile_ref)
        essentials = [r.skill_id for r in (gp.requirements if gp else []) if r.essential]
        gap_skill = next((s for s in essentials if s in ctx.gap_set), essentials[0] if essentials else "untracked")
        for rid in ids:
            if rid in seen:
                continue
            seen.add(rid)
            r = src.goal_resources[rid]
            active = (r.get("resource_type") or "") in ACTIVE_GOAL_TYPES
            gain = round(0.1 * ctx.gap_set[gap_skill].raw_gap, 6) if gap_skill in ctx.gap_set else 0.01
            out.append(Candidate(
                cand_id=f"B4:{rid}", kind="goal_practice" if active else "goal_resource", ref_id=rid,
                title=r.get("name") or rid, stream=streams.get(goal.goal_id, GOAL_STREAMS[0]),
                minutes=int(cfg["goal_resource_minutes"]), format=(r.get("resource_type") or "RESOURCE").upper(),
                difficulty=3, topic_ids=[], skill_ids=[gap_skill] if gap_skill != "untracked" else [],
                gains={gap_skill: gain}, generator="B4", goal_id=goal.goal_id, gap_skill=gap_skill,
                rule_ids=["GOAL_RESOURCE", f"GOAL_RESOURCE_{how}"], quality=0.8))
    return out


# --------------------------------------------------------------------------
# B5 vacation: revision of completed courses teaching the goal's gap skills
# --------------------------------------------------------------------------
def b5_vacation_revision(ctx: CandidateContext) -> list[Candidate]:
    if ongoing_codes(ctx):
        return []
    cfg, g, out = block_settings(), ctx.graph, []
    for k in ctx.gap_set:
        e = ctx.gap_set[k]
        if not any(c.stream in GOAL_STREAMS for c in e.contributions):
            continue
        for code in sorted(g.courses_teaching(k) & ctx.profile.completed_codes):
            topics = [t for t in g.topics_by_course.get(code, []) if k in g.topic_skills(t)]
            gains: dict[str, float] = {}
            for t in topics:
                for s, v in _topic_gains(ctx, t, 3, "media").items():
                    gains[s] = max(gains.get(s, 0.0), v)
            title = getattr(g.courses[code], "title", "") or code
            cand = _make(ctx, gen="B5", kind="revision", ref_id=f"{REV_PREFIX}{code}:goal", minutes=int(
                cfg["revision_minutes"]), title=f"Revision for your goal: {code} {title}", fmt="STUDY", difficulty=3,
                topic_ids=topics, skill_ids=sorted(gains), gains=gains, rule_ids=["VACATION_GOAL_REVISION",
                                                                                   f"COURSE:{code}"])
            if cand is not None:
                out.append(cand)
    return out


BLOCK_GENERATORS = (b1_revision, b2_open_material, b3_practice_sets, b4_goal_resources, b5_vacation_revision)


def block_ref_exists(graph: Any, ref_id: str) -> bool:
    """Existence for the refs weekly blocks carry that are not KB item ids."""
    if ref_id.startswith(PSET_PREFIX) or ref_id.startswith(REV_PREFIX):
        code = ref_id.split(":", 2)[1]
        return code in graph.courses
    src = getattr(graph, "weekly_sources", None)
    return bool(src and ref_id in src.goal_resources)


# --------------------------------------------------------------------------
# quiz suggestions (not weekly blocks)
# --------------------------------------------------------------------------
def quiz_suggestions(ctx: CandidateContext, practice_signals: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """Quizzes the recommender suggests; the student accepts one with a date and it becomes a fixed calendar event.
    Ranked by the ongoing course's weakest gap skill; a course the student struggled with in practice comes first
    (practice is not mastery evidence, only an ordering signal, D79)."""
    cfg, g = block_settings(), ctx.graph
    struggled = {c for c, s in (practice_signals or {}).items() if isinstance(s, dict) and s.get("struggled")}
    rows = []
    for code in ongoing_codes(ctx):
        skills = [s for s in g.course_skills(code) if s in ctx.gap_set]
        if not skills:
            continue
        skill = max(skills, key=lambda s: (ctx.gap_set[s].gap, s))
        topics = [t for t in g.topics_by_course.get(code, []) if skill in g.topic_skills(t)]
        topic = min(topics, key=lambda t: (ctx.topic_p(t), t)) if topics else None
        reason = ("you found its practice set hard" if code in struggled else
                  "to check where you stand before the next exam")
        rows.append((code not in struggled, -ctx.gap_set[skill].gap, code, {
            "course_code": code, "skill_id": skill, "topic_id": topic,
            "topic": g.topics[topic].title if topic else None,
            "title": f"Quiz: {getattr(g.courses[code], 'title', code)}", "reason": reason,
            "suggest_by": (ctx.now + timedelta(days=int(cfg["quiz_suggest_within_days"]))).date().isoformat(),
            "rule_ids": ["QUIZ_SUGGESTION"] + (["PRACTICE_STRUGGLE"] if code in struggled else [])}))
    rows.sort(key=lambda r: r[:3])
    return [r[3] for r in rows[: int(cfg["quiz_suggestions_max"])]]
