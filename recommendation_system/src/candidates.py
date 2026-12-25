"""Semester candidate generators (G1, G2, G7) and pre-ranking guardrails.

Generators walk the competency graph *backwards* from the gap set
(skill -> topics -> courses / resources / practice / assessments).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, time
from typing import Optional

from .gap import GapEntry, GapSet
from .graph import KnowledgeGraph
from .models import ACTIVE_KINDS, Goals, Mastery, Preferences, Profile

MEDIA_FORMATS = frozenset({"VIDEO", "READING", "CHAPTER", "ARTICLE", "LECTURE", "PODCAST"})
GAIN_FACTOR = {"course": 1.0, "open_course": 0.8, "media": 0.35, "practice": 0.5, "assessment": 0.25,
               "opportunity": 0.2, "revision": 0.3, "goal_resource": 0.35, "goal_practice": 0.5}


@dataclass(frozen=True)
class DeadlineLink:
    """A dated calendar commitment candidates can be urgent for."""
    event_id: str
    start: datetime
    lead_days: int
    topic_ids: tuple[str, ...] = ()
    skill_ids: tuple[str, ...] = ()
    course_code: Optional[str] = None


@dataclass
class Candidate:
    cand_id: str
    kind: str  # course | open_course | media | practice | assessment | opportunity
    ref_id: str
    title: str
    stream: str
    minutes: int
    format: str
    difficulty: float
    topic_ids: list[str]
    skill_ids: list[str]
    gains: dict[str, float]
    generator: str
    goal_id: Optional[str] = None
    gap_skill: Optional[str] = None
    rule_ids: list[str] = field(default_factory=list)
    credit_eligible: bool = False
    credits: int = 0
    quality: float = 0.7
    is_intro: bool = False
    deadline: Optional[datetime] = None
    lead_days: Optional[int] = None
    fixed_time: Optional[datetime] = None

    @property
    def active(self) -> bool:
        return self.kind in ACTIVE_KINDS


@dataclass
class CandidateContext:
    graph: KnowledgeGraph
    profile: Profile
    goals: Goals
    mastery: Mastery
    preferences: Preferences
    gap_set: GapSet
    now: datetime
    deadlines: list[DeadlineLink] = field(default_factory=list)

    @property
    def rules(self):
        return self.graph.rules

    def topic_p(self, topic_id: str) -> float:
        """Topic mastery; falls back to the mean mastery of the topic's skills."""
        tm = self.mastery.topics.get(topic_id)
        if tm is not None:
            return tm.p_mastery
        skills = self.graph.topic_skills(topic_id)
        if not skills:
            return 0.0
        return sum(self.mastery.skill(s).p_mastery for s in skills) / len(skills)

    def recent_fail(self, topic_id: str) -> bool:
        tm = self.mastery.topics.get(topic_id)
        return bool(tm and tm.recent_fail)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _topic_gains(ctx: CandidateContext, topic_id: str, depth: float, kind: str) -> dict[str, float]:
    gains: dict[str, float] = {}
    for teach in ctx.graph.topics[topic_id].teaches:
        entry = ctx.gap_set.get(teach.skill_id)
        if entry is None:
            continue
        room = max(0.0, teach.target_level - entry.current)
        depth_factor = min(1.0, depth / max(teach.target_level, 1e-9))
        g = min(entry.raw_gap, room) * teach.weight * depth_factor * GAIN_FACTOR[kind]
        if g > 0:
            gains[teach.skill_id] = round(g, 6)
    return gains


def _best_gap(ctx: CandidateContext, gains: dict[str, float]) -> Optional[GapEntry]:
    entries = [ctx.gap_set[k] for k in gains if k in ctx.gap_set]
    if not entries:
        return None
    return sorted(entries, key=lambda e: (-e.gap * gains[e.skill_id], e.skill_id))[0]


def _deadline_for(ctx: CandidateContext, topic_ids, skill_ids, course_code, goal_id):
    best: Optional[tuple[datetime, int]] = None
    for d in ctx.deadlines:
        if d.start < ctx.now:
            continue
        if (set(topic_ids) & set(d.topic_ids)) or (set(skill_ids) & set(d.skill_ids)) or (
            course_code and course_code == d.course_code
        ):
            if best is None or d.start < best[0]:
                best = (d.start, d.lead_days)
    if goal_id:
        for g in ctx.goals.current():
            if g.goal_id == goal_id and g.target_date:
                gd = datetime.combine(g.target_date, time(0, 0), tzinfo=ctx.now.tzinfo)
                if best is None or gd < best[0]:
                    best = (gd, ctx.rules.urgency_lead_days)
    return best


def _make(ctx: CandidateContext, *, gen: str, kind: str, ref_id: str, title: str, minutes: int,
          fmt: str, difficulty: float, topic_ids: list[str], skill_ids: list[str],
          gains: dict[str, float], rule_ids: Optional[list[str]] = None, course_code=None,
          **extra) -> Optional[Candidate]:
    entry = _best_gap(ctx, gains)
    if entry is None:
        return None
    # stream = the one with the largest gain-weighted contribution over ALL skills taught
    totals: dict[str, float] = {}
    for k, v in gains.items():
        for contrib in ctx.gap_set[k].contributions if k in ctx.gap_set else ():
            totals[contrib.stream] = totals.get(contrib.stream, 0.0) + v * contrib.amount
    order = {s: i for i, s in enumerate(ctx.goals.stream_order())}
    stream = sorted(totals, key=lambda s: (-round(totals[s], 9), order.get(s, 99), s))[0]
    # trace to the skill (and goal) contributing most within that stream
    best_k = max((k for k in gains if k in ctx.gap_set),
                 key=lambda k: (gains[k] * sum(c.amount for c in ctx.gap_set[k].contributions
                                               if c.stream == stream), k))
    entry = ctx.gap_set[best_k]
    goal_id = entry.goal_for_stream(stream)
    rule_ids = list(rule_ids or [])
    if any(ctx.recent_fail(t) for t in topic_ids):
        rule_ids.append("RECENT_FAIL_REMEDIATION")
    dl = _deadline_for(ctx, topic_ids, skill_ids, course_code, goal_id)
    return Candidate(
        cand_id=f"{gen}:{ref_id}", kind=kind, ref_id=ref_id, title=title, stream=stream,
        minutes=int(minutes), format=fmt, difficulty=difficulty, topic_ids=list(topic_ids),
        skill_ids=list(skill_ids), gains=gains, generator=gen, goal_id=goal_id,
        gap_skill=entry.skill_id, rule_ids=sorted(set(rule_ids)),
        deadline=dl[0] if dl else None, lead_days=dl[1] if dl else None, **extra,
    )


def gap_topics(ctx: CandidateContext) -> list[str]:
    """Topics teaching a gap skill, plus in-progress / recently failed topics. A goal-workbook topic written for a
    goal the student is not pursuing is left out: it reaches the gap set only through a linked skill it shares with
    the student's goal, and its material is framed for the other goal (journey P12: a startup programme offered
    to a student preparing for software interviews)."""
    goals = {g.profile_ref for g in ctx.goals.current()}
    out: set[str] = set()
    for k in ctx.gap_set:
        for tid, _ in ctx.graph.topics_by_skill.get(k, []):
            wg = getattr(ctx.graph.topics[tid], "workbook_goal", None) if tid in ctx.graph.topics else None
            if wg and goals and wg not in goals:
                continue
            out.add(tid)
    for tid, tm in ctx.mastery.topics.items():
        if (tm.in_progress or tm.recent_fail) and tid in ctx.graph.topics:
            out.add(tid)
    return sorted(out)


# --------------------------------------------------------------------------
# G1 - G6
# --------------------------------------------------------------------------
def g1_institute_courses(ctx: CandidateContext) -> list[Candidate]:
    g, done = ctx.graph, ctx.profile.completed_codes
    out: dict[str, Candidate] = {}
    for k in ctx.gap_set:
        for code in sorted(g.courses_teaching(k)):
            if code in done or code in out:
                continue
            course = g.courses[code]
            if not course.offered_in or any(a in done for a in course.anti_req):
                continue
            gains: dict[str, float] = {}
            for tid in g.topics_by_course[code]:
                for s, v in _topic_gains(ctx, tid, depth=4, kind="course").items():
                    gains[s] = max(gains.get(s, 0.0), v)
            rules = ["BACKLOG_REREG"] if code in ctx.profile.backlog_codes else []
            cand = _make(ctx, gen="G1", kind="course", ref_id=code, title=course.title,
                         minutes=course.credits * 14 * 60, fmt="COURSE", difficulty=3,
                         topic_ids=list(g.topics_by_course[code]), skill_ids=sorted(gains),
                         gains=gains, rule_ids=rules, course_code=code, credit_eligible=True,
                         credits=course.credits, quality=0.8)
            if cand:
                if code in ctx.profile.backlog_codes:
                    cand.stream = "BACKLOG"
                out[code] = cand
    return list(out.values())


def _resource_candidates(ctx: CandidateContext, gen: str, kind: str, want) -> list[Candidate]:
    g = ctx.graph
    topics = set(gap_topics(ctx))
    out = []
    for rid in sorted(g.resources):
        r = g.resources[rid]
        if not want(r):
            continue
        covered = [c for c in r.covers if c.topic_id in topics]
        if not covered:
            continue
        gains: dict[str, float] = {}
        for c in covered:
            for s, v in _topic_gains(ctx, c.topic_id, c.depth, kind).items():
                gains[s] = max(gains.get(s, 0.0), v)
        rules = ["NPTEL_OE_SUBSTITUTE"] if kind == "open_course" and r.credit_eligible else []
        credits = (r.credits or ctx.rules.open_course_default_credits) if r.credit_eligible else 0
        is_intro = r.intro or any(g.topics[c.topic_id].intro for c in covered)
        cand = _make(ctx, gen=gen, kind=kind, ref_id=rid, title=r.title, minutes=r.duration_min,
                     fmt=r.format, difficulty=r.difficulty, topic_ids=[c.topic_id for c in r.covers],
                     skill_ids=sorted(gains), gains=gains, rule_ids=rules,
                     credit_eligible=r.credit_eligible, credits=credits, quality=r.quality,
                     is_intro=is_intro)
        if cand:
            out.append(cand)
    return out


def g2_open_courses(ctx: CandidateContext) -> list[Candidate]:
    return _resource_candidates(ctx, "G2", "open_course", lambda r: r.format == "COURSE")


def g7_exploration(ctx: CandidateContext) -> list[Candidate]:
    """A student with no goal yet (exploring) gets one short sample per career goal in the KB: the shortest
    media unit (intro first) on a topic teaching one of that goal's essential skills, in the EXPLORE stream.
    Students with a goal get nothing from here. Only the engine's own goal profiles are sampled: the goals derived
    from the goal workbooks and placement tracks (``kb_source``, D30) are many and are reached by choosing them
    (onboarding's career search, chat), not by a sample of each."""
    from .models import EXPLORE_STREAM

    if ctx.goals.current():
        return []
    g = ctx.graph
    # the scheduler splits media longer than the student's max item length, so a sample may run to twice it
    cap = 2 * (ctx.preferences.max_item_minutes or ctx.rules.max_item_minutes)
    rejected = set(ctx.preferences.rejected_items)
    taken = set(gap_topics(ctx))  # topics the student's own gaps already cover are not a "sample" of a goal
    out, used = [], set()
    for gid in sorted(g.goal_profiles):
        gp = g.goal_profiles[gid]
        if getattr(gp, "kb_source", None):
            continue
        best = None
        for req in gp.requirements:
            if not req.essential:
                continue
            for tid, _ in g.topics_by_skill.get(req.skill_id, []):
                if tid in taken:
                    continue
                for rid, _depth in g.resources_by_topic.get(tid, []):
                    r = g.resources[rid]
                    if r.format not in MEDIA_FORMATS or r.duration_min > cap or rid in used or rid in rejected:
                        continue
                    intro = bool(r.intro or g.topics[tid].intro)
                    key = (not intro, r.duration_min, -r.quality, rid)
                    if best is None or key < best[0]:
                        best = (key, r, tid, req.skill_id, intro)
        if best is None:
            continue
        _, r, tid, skill, intro = best
        used.add(r.id)
        out.append(Candidate(
            cand_id=f"G7:{gid}:{r.id}", kind="media", ref_id=r.id, title=f"Explore {gp.name}: {r.title}",
            stream=EXPLORE_STREAM, minutes=r.duration_min, format=r.format, difficulty=r.difficulty,
            topic_ids=[c.topic_id for c in r.covers], skill_ids=[skill], gains={skill: 0.05}, generator="G7",
            goal_id=f"EXPLORE:{gid}", gap_skill=skill, rule_ids=["EXPLORATION_SAMPLE", f"GOAL_PROFILE:{gid}"],
            quality=r.quality, is_intro=intro))
    return out


# D79: the week is made of the weekly blocks (weekly_blocks.py); quizzes are suggested outside the week and
# opportunities are calendar events, so the old media/practice/assessment/opportunity generators are gone.
GENERATORS = (g1_institute_courses, g2_open_courses, g7_exploration)


# --------------------------------------------------------------------------
# Pre-ranking guardrails
# --------------------------------------------------------------------------
@dataclass
class GuardrailResult:
    kept: list[Candidate]
    dropped: list[tuple[Candidate, str]]


def _is_mastered(ctx: CandidateContext, cand: Candidate) -> bool:
    thr = ctx.rules.mastery_threshold
    if cand.kind == "opportunity" or cand.generator in ("B1", "B3", "B4"):
        return False
    if cand.skill_ids and all(ctx.mastery.skill(s).p_mastery >= thr for s in cand.skill_ids):
        return True
    if cand.kind != "course" and cand.topic_ids:
        if all(ctx.topic_p(t) >= thr and not ctx.recent_fail(t) for t in cand.topic_ids):
            return True
    return False


def _weak_prereqs(ctx: CandidateContext, cand: Candidate) -> list[tuple[str, str]]:
    """(advanced_topic, weak_prerequisite_topic) pairs for the candidate."""
    thr = ctx.rules.weak_prereq_threshold
    weak: list[tuple[str, str]] = []
    for tid in cand.topic_ids:
        for pt in ctx.graph.topics[tid].prereq_topics:
            if ctx.topic_p(pt) < thr and all(pt != w for _, w in weak):
                weak.append((tid, pt))
    return weak


def _prereq_candidates(ctx: CandidateContext, origin: Candidate, advanced: str,
                       topic_id: str) -> list[Candidate]:
    """Media + practice on a foundational topic.

    If the foundational topic itself teaches a gap skill, the item is traced to
    that gap; otherwise it inherits ``origin``'s stream / goal / gap skill.
    """
    g, out = ctx.graph, []
    cap = ctx.preferences.max_item_minutes or ctx.rules.max_item_minutes
    rules = {"PREREQ_SUBSTITUTION", f"PREREQ_FOR:{advanced}"}
    if "RECENT_FAIL_REMEDIATION" in origin.rule_ids:
        rules.add("RECENT_FAIL_REMEDIATION")
    own = _topic_gains(ctx, topic_id, depth=3, kind="practice")
    entry = _best_gap(ctx, own)
    trace = dict(stream=origin.stream, goal_id=origin.goal_id, gap_skill=origin.gap_skill)
    gains = {k: round(v * 0.8, 6) for k, v in origin.gains.items()}
    if entry is not None:
        trace = dict(stream=entry.stream, goal_id=entry.goal_id, gap_skill=entry.skill_id)
        gains = own
    common = dict(fixed_time=None, rule_ids=sorted(rules), gains=gains, **trace)
    for rid, _depth in sorted(g.resources_by_topic.get(topic_id, [])):
        r = g.resources[rid]
        if r.format not in MEDIA_FORMATS or r.duration_min > cap:
            continue
        out.append(replace(origin, cand_id=f"G3:{rid}", kind="media", ref_id=rid, title=r.title,
                           minutes=r.duration_min, format=r.format, difficulty=r.difficulty,
                           topic_ids=[c.topic_id for c in r.covers],
                           skill_ids=g.topic_skills(topic_id), generator="G3",
                           quality=r.quality, is_intro=r.intro, **common))
    for iid in sorted(g.practice_by_topic.get(topic_id, [])):
        it = g.practice[iid]
        out.append(replace(origin, cand_id=f"G4:{iid}", kind="practice", ref_id=iid, title=it.title,
                           minutes=max(1, round(it.time_limit_s / 60)), format=it.type,
                           difficulty=it.difficulty, topic_ids=list(it.topic_ids),
                           skill_ids=list(it.skills_evaluated or g.topic_skills(topic_id)),
                           generator="G4", quality=it.quality,
                           is_intro=g.topics[topic_id].intro, **common))
    return out


def apply_guardrails(ctx: CandidateContext, candidates: list[Candidate]) -> GuardrailResult:
    dropped: list[tuple[Candidate, str]] = []
    rejected = set(ctx.preferences.rejected_items)

    # 2) prerequisite substitution (runs first so injected items are filtered too)
    # worklist so injected foundational items are themselves checked (depth <= 3)
    staged: list[Candidate] = []
    work: list[tuple[Candidate, int]] = [(c, 0) for c in candidates]
    while work:
        c, depth = work.pop(0)
        # assessments are diagnostic, so they are never substituted
        # an ongoing course's own blocks (revision, practice set) are kept as they are (D79)
        weak = _weak_prereqs(ctx, c) if c.kind in ("media", "practice") and c.generator not in ("B1", "B3") else []
        if not weak or depth >= 3:
            staged.append(c)
            continue
        subs = [(nc, depth + 1) for advanced, pt in weak for nc in _prereq_candidates(ctx, c, advanced, pt)]
        if not subs:
            # no material on the foundation: keep the item and say so, rather than leave the student nothing
            c.rule_ids = sorted({*c.rule_ids, "WEAK_PREREQ_NO_MATERIAL", *(f"WEAK_PREREQ:{pt}" for _, pt in weak)})
            staged.append(c)
        elif c.kind == "practice" and any(ctx.recent_fail(t) for t in c.topic_ids):
            staged.append(c)  # keep targeted practice on the failed topic itself
        else:
            dropped.append((c, "PREREQ_SUBSTITUTED"))
        work.extend(subs)

    kept: list[Candidate] = []
    seen: dict[str, Candidate] = {}
    from .student_policy import course_excluded, exclusions
    ex = exclusions(ctx.preferences)
    for c in staged:
        if c.ref_id in rejected:
            dropped.append((c, "STICKY_REJECTION"))
        elif ex and (ex.title_excluded(c.title) or (
                c.kind == "course" and c.ref_id in ctx.graph.courses and course_excluded(
                    ctx.graph.courses[c.ref_id], ex, ctx.profile.programme_id, ctx.graph.course_skills(c.ref_id)))):
            # the student excluded this subject: a mixed item that still had a gain elsewhere is dropped too
            dropped.append((c, "EXCLUDED_SUBJECT"))
        elif _is_mastered(ctx, c):
            dropped.append((c, "ALREADY_MASTERED"))
        elif c.is_intro and any(ctx.mastery.skill(s).p_mastery >= ctx.rules.skip_ahead_threshold
                                for s in c.skill_ids):
            dropped.append((c, "SKIP_AHEAD"))
        elif c.ref_id in seen:
            prev = seen[c.ref_id]  # merge duplicates: keep union of rules, max gains
            prev.rule_ids = sorted(set(prev.rule_ids) | set(c.rule_ids))
            for k, v in c.gains.items():
                prev.gains[k] = max(prev.gains.get(k, 0.0), v)
        else:
            seen[c.ref_id] = c
            kept.append(c)
    return GuardrailResult(kept=kept, dropped=dropped)


def generate_candidates(ctx: CandidateContext) -> GuardrailResult:
    from .weekly_blocks import BLOCK_GENERATORS

    raw: list[Candidate] = []
    for gen in (*GENERATORS, *BLOCK_GENERATORS):
        raw.extend(gen(ctx))
    return apply_guardrails(ctx, raw)
