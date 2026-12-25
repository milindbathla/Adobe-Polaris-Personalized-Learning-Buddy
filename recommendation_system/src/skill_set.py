"""The student's skill object: what they committed to learn, and the study plan's jobs (D112).

Two halves, split by how often they change:

**What to learn** (``build``, stored with the student). Rebuilt only when what it is made of changes: goals,
courses taken or confirmed, the KB's topics (``made_from``). Commitments (``skill_targets``), each a skill with a
start and a due date:
  * goal skills, from the goals document (due: the goal's target date);
  * every skill of each course the student takes now or failed (due: the end of the term);
  * every skill of each course the student confirmed for a later term (``SkillSet.confirmed_courses``), bundled
    skills no goal asked for included, dated to that term.
A goal skill is studied through every topic that teaches it up to the goal's level, a course skill through that
course's topics. That is the only place a course and a goal differ: from there on a topic is a topic. Every
prerequisite joins, followed transitively, each topic once, in prerequisite order (depth-first post-order; topic
prerequisite cycles are rejected when the KB loads).

**How much is left and by when** (``plan``, worked out every time a plan is made, never stored):
  1. hours left: ``study_hours`` less the larger of what questions show (mastery) and the study blocks the student
     marked done. Only questions complete a topic (mastery at the threshold): a completed topic drops out, and what
     only it needed is not followed. A topic studied out but not completed gets a check quiz instead of more study;
     a topic failed on a quiz is studied again within ``scheduler.remediation_due_days``;
  2. due dates, backwards (Lawler 1973): a topic is due by the earliest of its own due date and, for each topic that
     needs it, that topic's due date less the days its hours take, and that topic's start;
  3. start dates, forwards (Chetto, Silly, Bouchentouf 1990): a topic starts no earlier than its own start and the
     day each prerequisite can be done.
After 2-3, studying the open topic with the earliest due date first meets every due date that can be met at all,
and never reaches a topic before what it needs. Days per hour come from the student's typical study week.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Optional

from .graph import KnowledgeGraph
from .models import Goals, Mastery, Profile, SkillEntry, SkillSet, TopicEntry, goal_requirements, settings
from .terms import term_end_date, term_key, term_start_date


@dataclass(frozen=True)
class SkillTarget:
    skill_id: str
    target_level: float
    source: str                  # goal | course | backlog
    ref: str                     # goal id or course code
    stream: str
    essential: bool
    start: Optional[date]
    end: Optional[date]
    prep: bool = False           # studied at the topics' prep_hours: a short-term goal (exam prep is one)
    course: Optional[str] = None  # exam prep for one course: only that course's topics (GoalInstance.course_code)


def skill_targets(graph: KnowledgeGraph, profile: Profile, goals: Goals, skill_set: Optional[SkillSet],
                  today: Optional[date] = None) -> list[SkillTarget]:
    out: list[SkillTarget] = []
    streams = goals.streams()
    for goal in goals.current():
        gp = graph.goal_profiles.get(goal.profile_ref)
        for req in goal_requirements(gp, goal):
            if req.skill_id in graph.skills:
                out.append(SkillTarget(req.skill_id, req.target_level, "goal", goal.goal_id, streams[goal.goal_id],
                                       req.essential, today, goal.target_date, prep=goal.horizon == "short",
                                       course=goal.course_code))

    def course(code: str, source: str, stream: str, start: Optional[date], term: str) -> None:
        # a course's work runs to the end of its term: which topics a mid-sem covers is not linked yet
        for k, teach in sorted(graph.course_skills(code).items()):
            out.append(SkillTarget(k, teach.target_level, source, code, stream, True, start, term_end_date(term)))

    for b in sorted(profile.backlogs, key=lambda b: b.code):
        if b.code in graph.courses:
            course(b.code, "backlog", "BACKLOG", today, profile.current_term)
    for code in sorted(set(profile.current_courses) - profile.backlog_codes):
        if code in graph.courses:
            course(code, "course", "GRADUATION", today, profile.current_term)
    now = term_key(profile.current_term)
    for c in (skill_set.confirmed_courses if skill_set else []):
        if c.code in graph.courses and term_key(c.term) > now and c.code not in profile.current_courses:
            course(c.code, "course", "GRADUATION", term_start_date(c.term), c.term)
    return out


def topic_mastery(graph: KnowledgeGraph, mastery: Mastery, topic_id: str) -> float:
    """The topic's own tested mastery, else how far its skills are towards the levels the topic teaches."""
    tm = mastery.topics.get(topic_id)
    if tm is not None and (tm.p_mastery or tm.recent_fail):
        return tm.p_mastery
    teaches = graph.topics[topic_id].teaches
    total = sum(t.weight for t in teaches)
    if not total:
        return 0.0
    return sum(t.weight * min(1.0, mastery.skill(t.skill_id).level_estimate / t.target_level)
               for t in teaches if t.target_level > 0) / total


def topic_completed(graph: KnowledgeGraph, mastery: Mastery, topic_id: str) -> bool:
    """A topic is completed only by answering questions on it: studying never completes it."""
    return topic_mastery(graph, mastery, topic_id) >= graph.rules.mastery_threshold


def quiz_topic(graph: KnowledgeGraph, mastery: Mastery, topic_id: str) -> dict[str, Any]:
    """A course topic and its required prerequisites for a topic quiz (D132), each with the student's mastery and
    whether it is mastered (``topic_mastery`` at the rules' ``mastery_threshold``). ``first_unmastered`` is the first
    prerequisite, in stored order, that is a course topic and is not mastered yet. Only direct, required
    prerequisites (``prereq_topics``; recommended ones only order study). Raises KeyError for an unknown topic and
    ValueError for a topic outside any course (workbook topics are not quizzed this way)."""
    t = graph.topics[topic_id]
    if not t.course_code:
        raise ValueError(f"{topic_id} is not a course topic")
    bar = graph.rules.mastery_threshold

    def row(tid: str) -> dict[str, Any]:
        tt, m = graph.topics[tid], topic_mastery(graph, mastery, tid)
        return {"topic_id": tid, "title": tt.title, "course_code": tt.course_code,
                "skill_id": tt.teaches[0].skill_id if tt.teaches else None,
                "mastery": round(m, 3), "mastered": m >= bar}

    prereqs = [row(p) for p in t.prereq_topics if p in graph.topics]
    first = next((p for p in prereqs if not p["mastered"] and p["course_code"]), None)
    same_course = [row(x) for x in sorted(graph.topics) if x != topic_id
                   and graph.topics[x].course_code == t.course_code]
    return {"topic": row(topic_id), "prereqs": prereqs, "first_unmastered": first, "mastery_threshold": bar,
            "course_topics": same_course}


_STOP = {"the", "and", "for", "with", "of", "to", "in", "on", "a", "an", "me", "quiz", "test", "my", "basics",
         "introduction", "intro", "topic", "about"}


def _words(text: str) -> set[str]:
    import re
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2 and w not in _STOP}


def find_course_topics(graph: KnowledgeGraph, query: str, prefer: list[str], limit: int = 5) -> list[dict[str, Any]]:
    """Course topics matching typed words (no model, D132): the share of the query's words in the topic's title,
    with the course title as weaker evidence. The student's own courses rank first, then their departments.
    Workbook (goal) topics are left out: a topic quiz is on a course topic."""
    q = _words(query)
    if not q:
        return []
    # a course code typed with the topic names the course: search only it, and do not count the code as a topic word
    named = {c for c in graph.courses if c.lower() in q}
    if q - {c.lower() for c in named}:
        q -= {c.lower() for c in named}
    else:
        named = set()
    pref = {c.upper() for c in prefer}
    depts = {"".join(ch for ch in c if ch.isalpha()) for c in pref}
    hits = []
    for tid, t in graph.topics.items():
        if not t.course_code or (named and t.course_code not in named):
            continue
        tw = _words(t.title)
        course = graph.courses.get(t.course_code)
        cw = _words(course.title) if course else set()
        own = len(q & tw) / len(q)
        score = own + 0.3 * len(q & (cw - tw)) / len(q)
        # the words ARE a course's title ("classical dynamics", PHY112): its topics beat a one-word title match elsewhere
        titled = len(q) > 1 and q == cw
        if titled:
            score = 1.5 + own
        if own == 0 and not (q & cw and q <= tw | cw | {t.course_code.lower()}):
            continue
        rank = 0 if t.course_code.upper() in pref else 1 if "".join(ch for ch in t.course_code if ch.isalpha()) in depts else 2
        hits.append((-round(score, 3), rank, t.course_code, tid, score))
    hits.sort()
    if hits and len(q) > 1 and q == _words(getattr(graph.courses.get(hits[0][2]), "title", "")):
        limit = max(limit, 8)  # a named course: offer its topics, not just the first few
    return [{"topic_id": tid, "title": graph.topics[tid].title, "course_code": cc,
             "course_title": graph.courses[cc].title if cc in graph.courses else "",
             "skill_id": graph.topics[tid].teaches[0].skill_id if graph.topics[tid].teaches else None,
             "score": round(sc, 3), "own_course": r == 0} for _s, r, cc, tid, sc in hits[:limit]]


def update_rate(rate: float, counted: int, planned_h: float, actual_h: float) -> float:
    """One step of the learning rate (D134): gradient descent on (log rate - log observed)^2, i.e. a move in log space
    towards ``planned/actual``. The step is 1/(counted+2), so the start rate 1 weighs as one observation and early
    topics move the rate most (6 h planned, 4 h taken: 1 -> 1.22); it never falls below ``step_min`` so the rate keeps
    following the student."""
    c = settings("scheduler")["learning_rate"]
    obs = min(max(planned_h / actual_h, c["obs_min"]), c["obs_max"])
    step = max(c["step_min"], 1 / (counted + 2))
    return round(min(max(math.exp(math.log(rate) + step * (math.log(obs) - math.log(rate))), c["rate_min"]),
                     c["rate_max"]), 4)


def learn(graph: KnowledgeGraph, doc: SkillSet, profile: Profile, mastery: Mastery,
          done_minutes: dict[str, float]) -> None:
    """Counts each topic the student completed (by questions) and studied for into ``profile.learning_rate``, once,
    against its nominal hours (``prep_hours`` when it is studied as prep, else ``study_hours``)."""
    floor = settings("scheduler")["learning_rate"]["min_actual_minutes"]
    for t in doc.topics:
        mins = done_minutes.get(t.topic_id, 0.0)
        if t.topic_id in profile.rate_counted or t.topic_id not in graph.topics or mins < floor \
                or not topic_completed(graph, mastery, t.topic_id):
            continue
        planned = nominal_hours(graph, t.topic_id, t.prep)  # the hours the plan gave it, default included
        if planned > 0:
            profile.learning_rate = update_rate(profile.learning_rate, len(profile.rate_counted), planned, mins / 60)
            profile.rate_counted.append(t.topic_id)


def nominal_hours(graph: KnowledgeGraph, topic_id: str, prep: bool = False) -> float:
    """The hours a topic takes from scratch (``prep_hours`` for a short-term goal or exam prep, else ``study_hours``).
    A topic the KB gives no time (0 or missing: most goal-workbook topics list no resource to time them by) takes the
    configured default. It used to count as studied out, so S5099's DSA goal got 77 check quizzes and no study."""
    t = graph.topics[topic_id]
    hours = t.prep_hours if prep else t.study_hours
    if hours and hours > 0:
        return hours
    cfg = settings("scheduler")
    return float(cfg["default_topic_prep_hours"] if prep else cfg["default_topic_study_hours"])


def topic_hours_left(graph: KnowledgeGraph, mastery: Mastery, topic_id: str, done_minutes: float = 0.0,
                     prep: bool = False, rate: float = 1.0) -> float:
    """Study hours still to schedule: ``study_hours`` (``prep_hours`` for a short-term goal or exam prep) less what the student already knows (mastery from questions)
    or already studied, whichever is larger (one is not added to the other). Studying lowers the hours, never the
    mastery. A completed topic needs none."""
    hours = nominal_hours(graph, topic_id, prep) / rate
    if hours <= 0 or topic_completed(graph, mastery, topic_id):
        return 0.0
    share = max(topic_mastery(graph, mastery, topic_id), done_minutes / 60 / hours)
    return round(max(0.0, hours * (1.0 - share)), 2)


def quiz_order(graph: KnowledgeGraph, gaps: dict[str, Any], doc: SkillSet,
               today: Optional[date] = None) -> list[dict[str, Any]]:
    """The skills a quiz should cover, in order (D130): the gap set's skills (the skill set's skills with a gap left),
    without non-course skills (kind NONCOURSE: the question bank has nothing to test them with; the plan still gives
    them time) and without skills that start later (a course confirmed for next term). Prerequisites come first: a
    skill taught by a topic that another skill's topic needs (the stored skill object's topic prerequisites). Then
    the earliest deadline (undated last), then the largest gap."""
    keep = {k: g for k, g in gaps.items()
            if graph.skills.get(k) is not None and graph.skills[k].kind != "NONCOURSE"
            and not (today and g.start and g.start > today)}

    def taught(tid: str) -> set[str]:
        return {x.skill_id for x in graph.topics[tid].teaches} if tid in graph.topics else set()

    prereq_of: dict[str, set[str]] = {}
    for e in doc.topics:
        needs = taught(e.topic_id) & keep.keys()
        for p in e.prereqs:
            for s in taught(p) & keep.keys():
                for k in needs - {s}:
                    prereq_of.setdefault(s, set()).add(k)
    order = sorted(keep, key=lambda k: (k not in prereq_of, keep[k].due or date.max, -keep[k].gap, k))
    return [{"skill_id": k, "rank": i, "prereq_of": sorted(prereq_of.get(k, ())), "due": keep[k].due,
             "gap": keep[k].gap} for i, k in enumerate(order)]


def commitment_topics(graph: KnowledgeGraph, t: SkillTarget) -> list[str]:
    """The topics a commitment is studied through: a goal skill, every topic teaching it up to the goal's level; a
    course skill, that course's topics teaching it; exam prep for a course, that course's topics only."""
    course = t.course if t.source == "goal" else t.ref
    return sorted(tid for tid, teach in graph.topics_by_skill.get(t.skill_id, [])
                  if (graph.topics[tid].course_code == course if course
                      else teach.target_level <= t.target_level))


# how build() follows topics: part of the stamp, so a stored skill object built by an older rule is rebuilt
BUILD_RULES = "goal-skills-follow-required-prereqs-only;course-exam-prep-own-topics"


def made_from(graph: KnowledgeGraph, profile: Profile, goals: Goals, doc: Optional[SkillSet]) -> str:
    """A stamp of everything the stored skill object is built from: when it changes, the object is rebuilt."""
    kb = getattr(graph, "_skill_stamp", None)
    if kb is None:  # the KB's part, once per loaded graph
        kb = graph._skill_stamp = json.dumps(
            [[t.id, t.course_code, sorted(t.prereq_topics), sorted(t.recommended_topics),
              sorted((x.skill_id, x.target_level) for x in t.teaches)]
             for t in sorted(graph.topics.values(), key=lambda t: t.id)]
            + [[gp_id, sorted((r.skill_id, r.target_level, r.essential) for r in gp.requirements)]
               for gp_id, gp in sorted(graph.goal_profiles.items())]
            + [graph.rules.optional_skill_factor, settings("scheduler")["recommended_prereq_share"],
               BUILD_RULES], default=str)
    mine = json.dumps([[(g.goal_id, g.profile_ref, g.target_date) for g in goals.current()],
                       sorted(goals.streams().items()), sorted((k, goals.weight(k)) for k in set(goals.streams().values())
                                                                | {"BACKLOG", "GRADUATION"}),
                       [(g.horizon, [(r.skill_id, r.target_level, r.essential) for r in g.skills]) for g in goals.current()],
                       profile.current_term, sorted(profile.current_courses), sorted(profile.backlog_codes),
                       [(c.code, c.term) for c in (doc.confirmed_courses if doc else [])]], default=str)
    return hashlib.sha1((kb + mine).encode()).hexdigest()[:16]


def build(graph: KnowledgeGraph, profile: Profile, goals: Goals, doc: Optional[SkillSet]) -> SkillSet:
    """What to learn: the committed skills and every topic they need, in prerequisite order."""
    skills: dict[str, SkillEntry] = {}
    topics: dict[str, TopicEntry] = {}
    roots: list[str] = []
    # the student studies their current courses' topics on their own. They leave the pool, and join it at prep_hours
    # only through a short-term goal (exam prep, D186)
    current = set(profile.current_courses) | profile.backlog_codes
    own = {tid for code in current for tid in graph.topics_by_course.get(code, [])}
    targets = [t for t in skill_targets(graph, profile, goals, doc)
               if t.source == "goal" or t.ref not in current]
    # earliest due first, so a topic several commitments need is studied for the one due first
    for t in sorted(targets, key=lambda t: (t.end or date.max, t.skill_id, t.ref)):
        e = skills.setdefault(t.skill_id, SkillEntry(skill_id=t.skill_id, target_level=t.target_level))
        e.target_level = max(e.target_level, t.target_level)
        e.sources.append(f"{t.source}:{t.ref}" + (f"@{t.start.isoformat()}" if t.start else ""))
        e.start = min(filter(None, (e.start, t.start)), default=None)
        e.due = min(filter(None, (e.due, t.end)), default=None)
        importance = goals.weight(t.stream) * (1.0 if t.essential else graph.rules.optional_skill_factor)
        goal_id = t.ref if t.source == "goal" else None
        for root in commitment_topics(graph, t):
            stack, seen = [root], set()
            while stack:  # the root and every topic it needs
                tid = stack.pop()
                if tid in seen or tid not in graph.topics or (tid in own and not t.prep):
                    continue
                seen.add(tid)
                e2 = topics.get(tid) or topics.setdefault(tid, TopicEntry(
                    topic_id=tid, study_for=t.skill_id, stream=t.stream, goal_id=goal_id, importance=importance))
                e2.prep = e2.prep or t.prep  # a short-term goal or exam prep: the shorter prep hours
                e2.importance = max(e2.importance, importance)
                if tid == root:
                    roots.append(tid)
                    e2.skills = sorted(set(e2.skills) | {t.skill_id})
                    e2.start = min(filter(None, (e2.start, t.start)), default=None)
                    e2.due = min(filter(None, (e2.due, t.end)), default=None)
                # a goal skill follows required prerequisites only: "recommended" links pulled whole other tracks
                # in (a drone track's frames and rigid-body topics under DSA). A course keeps both, as before
                stack.extend(graph.topics[tid].prereq_topics + ([] if t.source == "goal"
                                                                else graph.topics[tid].recommended_topics))
    share = float(settings("scheduler")["recommended_prereq_share"])
    for e2 in topics.values():
        tp = graph.topics[e2.topic_id]
        e2.shares = {**{p: share for p in tp.recommended_topics if p in topics},
                     **{p: 1.0 for p in tp.prereq_topics if p in topics}}
        e2.prereqs = list(e2.shares)

    order: list[str] = []
    placed: set[str] = set()

    def visit(tid: str) -> None:  # prerequisite order: depth-first post-order
        if tid in placed:
            return
        placed.add(tid)
        for p in topics[tid].prereqs:
            visit(p)
        order.append(tid)

    for tid in sorted(dict.fromkeys(roots), key=lambda k: (topics[k].due or date.max, k)):
        visit(tid)
    return SkillSet(student_id=profile.student_id, confirmed_courses=list(doc.confirmed_courses) if doc else [],
                    made_from=made_from(graph, profile, goals, doc),
                    skills=sorted(skills.values(), key=lambda e: e.skill_id), topics=[topics[k] for k in order])


@dataclass
class Job:
    """A topic to study now: the planner's unit of work."""
    topic_id: str
    minutes: int
    study_for: str
    skills: list[str]
    prereqs: list[str]
    stream: str
    goal_id: Optional[str]
    importance: float
    start: date
    due: Optional[date]
    retry: bool = False
    check: bool = False          # studied out but not completed: a check quiz, not more study
    shares: dict[str, float] = field(default_factory=dict)  # per prereq: the share of it to do first
    value: float = 0.0           # what finishing it is worth: its own goals' gap, plus the worth of what needs it
    prep: bool = False           # a short-term goal's topic (exam prep): funded first in the week (weekly_scheduler)


@dataclass
class TopicPlan:
    jobs: list[Job]                                            # topological order, most valuable ready topic first
    hours_by_skill: dict[str, float]                           # each skill's topics and what they need, still to do
    warnings: list[str] = field(default_factory=list)


def plan(graph: KnowledgeGraph, doc: SkillSet, mastery: Mastery, now: datetime, week_minutes: int,
         done_minutes: Optional[dict[str, float]] = None, rate: float = 1.0,
         excluded: frozenset[str] = frozenset()) -> TopicPlan:
    """How much is left and by when, for ``now``. ``week_minutes``: a typical week's study time, for days per hour.
    ``done_minutes``: study minutes the student marked done, per topic. ``rate``: the student's learning rate (D134).
    ``excluded``: skills the student removed; a topic only they need is not studied."""
    today = now.date()
    done = done_minutes or {}
    per_day = max(week_minutes, 60) / 7

    def days(minutes: int) -> timedelta:
        return timedelta(days=math.ceil(minutes / per_day))

    entries = {t.topic_id: t for t in doc.topics}
    check_minutes = int(settings("scheduler")["check_quiz_minutes"])
    completed = {k for k in entries if k not in graph.topics or topic_completed(graph, mastery, k)}
    left = {k: math.ceil(topic_hours_left(graph, mastery, k, done.get(k, 0.0), entries[k].prep, rate) * 60) for k in entries
            if k not in completed}
    open_skills = {e.skill_id for e in doc.skills
                   if e.skill_id not in excluded and mastery.skill(e.skill_id).level_estimate < e.target_level}

    # 1. what is still needed: unmet skills' topics not completed, and what they need, stopping at completed ones
    reach: dict[str, set[str]] = {}
    needed: set[str] = set()
    for k, t in entries.items():
        for sk in set(t.skills) & open_skills:
            stack = [k]
            while stack:
                tid = stack.pop()
                if tid in completed or tid in reach.setdefault(sk, set()):
                    continue
                reach[sk].add(tid)
                needed.add(tid)
                stack.extend(entries[tid].prereqs)
    due_of = {e.skill_id: e.due or date.max for e in doc.skills}

    def studied_for(k: str, first_asked: str) -> str:
        """The skill the topic is shown under: the one it was added for, until that skill is met."""
        if k in reach.get(first_asked, ()):
            return first_asked
        return min((sk for sk in reach if k in reach[sk]), key=lambda sk: (due_of[sk], sk), default=first_asked)

    jobs = {k: Job(k, left[k] or check_minutes, studied_for(k, t.study_for), list(t.skills), [p for p in t.prereqs if p in needed],
                   t.stream, t.goal_id, t.importance, t.start or today, t.due, check=left[k] <= 0,
                   shares={p: t.shares.get(p, 1.0) for p in t.prereqs if p in needed}, prep=t.prep)
            for k, t in entries.items() if k in needed}
    order = [k for k in entries if k in jobs]
    # a topic failed on a test is studied again soon, without waiting for its prerequisites (it was studied before).
    # The hours studied before the failed test do not count: they did not get the topic completed
    retry_due = today + timedelta(days=int(settings("scheduler")["remediation_due_days"]))
    for tid in sorted(mastery.topics):
        m = math.ceil(topic_hours_left(graph, mastery, tid, 0.0, tid in entries and entries[tid].prep, rate) * 60) \
            if tid in graph.topics else 0
        if not mastery.topics[tid].recent_fail or m <= 0:
            continue
        taught = set(graph.topic_skills(tid))
        if tid not in jobs and taught and taught <= excluded:
            continue
        if tid not in jobs:
            skill = next(iter(graph.topic_skills(tid)), "untracked")
            jobs[tid] = Job(tid, m, skill, [skill], [], "GRADUATION", None, 1.0, today, None)
            order.append(tid)
        j = jobs[tid]
        j.retry, j.check, j.minutes, j.prereqs, j.shares, j.start = True, False, m, [], {}, today
        j.due = min(filter(None, (j.due, retry_due)), default=None)

    def first(p: str, share: float) -> int:  # minutes of a prerequisite done before what needs it starts
        return math.ceil(jobs[p].minutes * share)

    # value, backwards: a topic is worth the gap it closes on its own goals (importance x how far each skill it
    # teaches is from its target), plus the worth of every topic that needs it, required or recommended
    level = {e.skill_id: (mastery.skill(e.skill_id).level_estimate, e.target_level) for e in doc.skills}
    for tid in reversed(order):
        j = jobs[tid]
        gap = max((1 - min(1.0, lv / tg) for lv, tg in (level[k] for k in j.skills if k in level) if tg > 0),
                  default=0.0)
        j.value += j.importance * gap
        for p in j.prereqs:
            jobs[p].value += j.value

    for tid in reversed(order):  # due dates, backwards: what needs a topic is settled before the topic
        j = jobs[tid]
        for p in j.prereqs:
            # p's share must be done by the latest day j can start (and by j's own later start)
            latest = (j.due - days(j.minutes)) if j.due else None
            for d in (latest + days(jobs[p].minutes - first(p, j.shares[p])) if latest else None,
                      j.start if j.start > today else None):
                if d is not None:
                    d = min(d, j.due) if j.due else d
                    jobs[p].due = min(jobs[p].due or d, d)
    warnings: list[str] = []
    for tid in order:  # start dates, forwards: a topic starts once the share it needs of each prerequisite is done
        j = jobs[tid]
        j.start = max([max(j.start, today)] + [jobs[p].start + days(first(p, j.shares[p])) for p in j.prereqs if j.shares[p] > 0])
        if j.due and j.start + days(j.minutes) > j.due:
            warnings.append(f"TOPIC_LATE:{tid}: {math.ceil(j.minutes / 60)} h from {j.start.isoformat()} "
                            f"does not fit by {j.due.isoformat()}")

    # topological sort with priority (Kahn, with a heap): of the topics whose prerequisites are all placed, the
    # earliest due goes next, and on a tie the most valuable. If the student stops early, what they did first is the
    # work that mattered most and what it needs
    indeg = {k: len(jobs[k].prereqs) for k in order}
    needs = {k: [] for k in order}
    for k in order:
        for p in jobs[k].prereqs:
            needs[p].append(k)
    pos = {k: i for i, k in enumerate(order)}
    heap = [((jobs[k].due or date.max), -jobs[k].value, pos[k], k) for k in order if indeg[k] == 0]
    heapq.heapify(heap)
    ranked: list[str] = []
    while heap:
        *_, k = heapq.heappop(heap)
        ranked.append(k)
        for c in needs[k]:
            indeg[c] -= 1
            if indeg[c] == 0:
                heapq.heappush(heap, ((jobs[c].due or date.max), -jobs[c].value, pos[c], c))
    hours = {sk: round(sum(jobs[k].minutes for k in ks if not jobs[k].check) / 60, 2) for sk, ks in reach.items()}
    return TopicPlan([jobs[k] for k in ranked], hours, warnings)
