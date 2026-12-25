"""Rolling 2-week planner: the skill object's topics into one-hour study blocks (D112).

Jobs come from the skill object (src/skill_set.py ``plan``): one per topic, with minutes left, a start date and a
due date already moved so prerequisites come first. Per week:
 1. capacity: free minutes from the calendar (capped by preferences.hours_per_week), less the student's pinned
    blocks and exam-week revision (exam_mode), and a small buffer (exam prep is a short-term goal: its topics are in the pool, D186);
 2. minutes per topic (``allocate``): the least each topic must get this week so every due date can still be met
    (an earliest-deadline-first backward pass over the weeks to come), raised to an even pace (minutes left over
    weeks left) in due order; what the week cannot hold is a clash, said to the student, with the most important
    topics served first; spare time goes to undated goals by importance, else stays free. Hours the student set for
    a goal (preferences.goal_hours) are that goal's, exactly;
 3. lanes: a skill's topics are one lane, its minutes rounded to whole hours (``block_unit_minutes``);
 4. blocks: one hour from each lane in turn, in due order, each on the least-loaded day, at most
    ``max_blocks_per_task_per_day`` of a lane a day unless its due date is close. An hour is split only for a free
    gap shorter than an hour (30 now, 30 later) or a lane's last minutes;
 5. a topic studied out but not completed gets a 15-minute check quiz (``check_quiz_minutes``), not more study:
    only questions complete a topic. Quizzes beyond the week's free time wait for the next week;
 6. topics into blocks, in time order: a lane's block goes to its earliest-due topic (most valuable on a tie) whose
    prerequisites are done far enough (all of a required one, ``recommended_prereq_share`` of a recommended one); a
    topic still waiting gives its block to the prerequisite holding it up.
A block names its topic; finding material for it is the agent's job (D112).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Optional

from .calendar_view import CalendarView, Interval, week_label, week_start
from .gap import GapSet
from .graph import KnowledgeGraph
from .models import (
    GOAL_STREAMS,
    Goals,
    Profile,
    ReasonTrace,
    WeeklyItem,
    WeeklyPlan,
    WeekSummary,
    settings,
)
from .student_policy import goal_hours


def scheduler_settings() -> dict[str, Any]:
    return settings("scheduler")


def exam_revision_settings() -> dict[str, Any]:
    return {"enabled": True, "share": 0.5, "lead_days": 7, "min_minutes": 20, **settings("weekly", "exam_revision")}


class _Slots:
    def __init__(self, slots: list[Interval]):
        self.slots = sorted(slots, key=lambda i: i.start)

    def place(self, minutes: int, lo: Optional[datetime] = None, hi: Optional[datetime] = None,
              exact: Optional[datetime] = None, day_used: Optional[dict[date, int]] = None,
              day_cap: Optional[int] = None, spread: bool = False) -> Optional[datetime]:
        """First fit. With ``day_cap``, days already holding ``day_cap`` minutes are skipped; if no other day
        fits, the earliest slot is used anyway (a full day beats an unscheduled item).

        ``spread``: instead of the first day with room, the least-loaded day that has room (earliest start on a
        tie), within ``day_cap`` when any day allows it. Study units use it so a light week is spread over its
        study days rather than packed into its first evenings (UPSC journey)."""
        if spread and day_used is not None and exact is None:
            at = self._place_spread(minutes, lo, hi, day_used, day_cap)
            if at is not None:
                day_used[at.date()] = day_used.get(at.date(), 0) + minutes
            return at
        if day_cap is not None and day_used is not None and exact is None:
            at = self._place(minutes, lo, hi, None, lambda d: day_used.get(d, 0) + minutes <= day_cap)
            if at is None:
                at = self._place(minutes, lo, hi, None, None)
            if at is not None:
                day_used[at.date()] = day_used.get(at.date(), 0) + minutes
            return at
        at = self._place(minutes, lo, hi, exact, None)
        if at is not None and day_used is not None:
            day_used[at.date()] = day_used.get(at.date(), 0) + minutes
        return at

    def longest(self, lo: datetime, hi: datetime, day_ok: Any = None) -> int:
        """Minutes in the longest free gap between lo and hi on a day ``day_ok`` allows."""
        best = 0
        for sl in self.slots:
            s, e = max(sl.start, lo), min(sl.end, hi)
            if e > s and (day_ok is None or day_ok(s.date())):
                best = max(best, int((e - s).total_seconds() // 60))
        return best

    def _place_spread(self, minutes: int, lo: Optional[datetime], hi: Optional[datetime],
                      day_used: dict[date, int], day_cap: Optional[int],
                      day_ok: Any = None) -> Optional[datetime]:
        need = timedelta(minutes=minutes)
        options = []  # (over the cap, minutes already on that day, start, slot index)
        for idx, sl in enumerate(self.slots):
            s = max(sl.start, lo) if lo else sl.start
            e = min(sl.end, hi) if hi else sl.end
            if e - s < need or (day_ok is not None and not day_ok(s.date())):
                continue
            used = day_used.get(s.date(), 0)
            over = day_cap is not None and used + minutes > day_cap
            options.append((over, used, s, idx))
        if not options:
            return None
        _, _, s, idx = min(options)
        sl = self.slots[idx]
        rest = [Interval(sl.start, s), Interval(s + need, sl.end)]
        self.slots[idx:idx + 1] = [r for r in rest if r.minutes > 0]
        return s

    def _place(self, minutes, lo, hi, exact, day_ok) -> Optional[datetime]:
        need = timedelta(minutes=minutes)
        for idx, sl in enumerate(self.slots):
            if day_ok is not None and not day_ok(sl.start.date()):
                continue
            if exact is not None:
                if not (sl.start <= exact and exact + need <= sl.end):
                    continue
                s = exact
            else:
                s = max(sl.start, lo) if lo else sl.start
                e = min(sl.end, hi) if hi else sl.end
                if e - s < need:
                    continue
            rest = [Interval(sl.start, s), Interval(s + need, sl.end)]
            self.slots[idx:idx + 1] = [r for r in rest if r.minutes > 0]
            return s
        return None


@dataclass
class Task:
    """One topic to study: a job with minutes, a start and a due date (the skill object's TopicEntry)."""
    key: str                     # the topic id
    skill_id: str                # the skill it is studied for: one skill's blocks are a lane, mixed with others
    stream: str
    goal_id: Optional[str]
    importance: float
    start: date
    end: Optional[date]
    minutes: int
    prereqs: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)   # the skills it teaches that were asked for (else pulled in)
    retry: bool = False          # failed on a test: re-studied now, its prerequisites were met before
    check: bool = False          # studied out, not completed: a check quiz (only questions complete a topic)
    shares: dict[str, float] = field(default_factory=dict)  # per prereq: the share of it to do first
    total: int = 0               # minutes at the start of the plan, for the shares
    prep: bool = False           # exam prep (a short-term goal): its pace is funded before any long-term goal's

    @property
    def minutes_left(self) -> int:
        return self.minutes

    def weeks_left(self, week: date) -> Optional[int]:
        return None if self.end is None else max(1, math.ceil((self.end - week).days / 7))


def allocate(tasks: list[Task], week: date, capacity: int, typical: int) -> tuple[dict[str, int], list[str]]:
    """Minutes per task for the week starting ``week``.

    ``capacity``: this week's study minutes; ``typical``: a later week's, for the weeks to come.
    1. minimum: earliest-deadline-first backward pass. Tasks ending by a date need their hours by then; what the
       weeks after this one cannot hold must be done this week. If the minimums do not fit, the most important
       tasks keep theirs and the rest is a clash note;
    2. even pace: each task's hours left over its weeks left, in deadline order, never below its minimum;
    3. spare: what is still free goes to the undated tasks (a goal with no target date) in proportion to their
       importance; a dated task is not pushed ahead of its pace, so the rest of the week stays free."""
    end_week = week + timedelta(days=7)
    cap = {t.key: t.minutes_left for t in tasks}
    active = [t for t in tasks if cap[t.key] > 0 and t.start < end_week]
    dated = sorted((t for t in active if t.end), key=lambda t: (t.end, -t.importance, t.key))
    need: dict[str, int] = {}
    cum = given = 0
    for t in dated:
        cum += t.minutes_left
        must = max(0, cum - (t.weeks_left(week) - 1) * typical)
        need[t.key] = min(cap[t.key], max(0, must - given))
        if t.prep:  # exam prep outranks goal study: its even pace is a minimum, not what is left over
            need[t.key] = max(need[t.key], min(cap[t.key], math.ceil(t.minutes_left / t.weeks_left(week))))
        given += need[t.key]
    alloc = {t.key: 0 for t in active}
    room = capacity
    short: dict[str, tuple[int, date]] = {}  # per skill: minutes the week cannot give, and the earliest due date
    for t in sorted(dated, key=lambda t: (not t.prep, -t.importance, t.end, t.key)):  # exam prep first
        alloc[t.key] = min(need[t.key], room)
        room -= alloc[t.key]
        if alloc[t.key] < need[t.key]:
            m, d = short.get(t.skill_id, (0, t.end))
            short[t.skill_id] = (m + need[t.key] - alloc[t.key], min(d, t.end))
    notes = [f"DEADLINE_CLASH: {k} needs {math.ceil(m / 60)} h more this week than is free to finish by "
             f"{d.isoformat()}" for k, (m, d) in sorted(short.items(), key=lambda x: (x[1][1], x[0]))]
    for t in dated:
        pace = min(cap[t.key], math.ceil(t.minutes_left / t.weeks_left(week)))
        extra = min(max(0, pace - alloc[t.key]), room)
        alloc[t.key] += extra
        room -= extra
    while room > 0:
        open_ = [t for t in active if t.end is None and alloc[t.key] < cap[t.key] and t.importance > 0]
        if not open_:
            break
        total = sum(t.importance for t in open_)
        spent = 0
        for t in sorted(open_, key=lambda t: (-t.importance, t.end or date.max, t.key)):
            give = min(cap[t.key] - alloc[t.key], max(1, math.floor(room * t.importance / total)), room - spent)
            alloc[t.key] += give
            spent += give
            if spent >= room:
                break
        room -= spent
        if not spent:
            break
    return {k: v for k, v in alloc.items() if v > 0}, notes


def block_sizes(minutes: int, unit: int) -> list[int]:
    """Whole units, and the minutes left over as one shorter block."""
    n, rest = divmod(minutes, unit)
    return [unit] * n + ([rest] if rest else [])


def whole_units(alloc: dict[str, int], tasks: list[Task], unit: int) -> dict[str, int]:
    """Round each task's minutes down to whole units, then give the freed units back one at a time to the tasks that
    were cut, so the week's total never grows: first to streams the rounding left with nothing (a goal split into
    several small tasks must not lose its whole week to another), then in deadline order. A task needing less than a
    unit to finish keeps exactly what it needs."""
    by_key = {t.key: t for t in tasks}
    out, free = {}, 0
    for k, m in alloc.items():
        keep = m if m >= by_key[k].minutes_left else m - m % unit
        out[k], free = keep, free + m - keep
    fed = {by_key[k].stream for k, m in out.items() if m > 0}
    for k in sorted((k for k in out if out[k] < alloc[k]),
                    key=lambda k: (by_key[k].stream in fed, by_key[k].end or date.max, -by_key[k].importance, k)):
        add = min(unit, by_key[k].minutes_left - out[k])
        if add <= free:
            out[k], free = out[k] + add, free - add
    return out


def pool_short_lanes(per_lane: dict[str, int], lanes: dict[str, Task], shortest: int) -> dict[str, int]:
    """A goal's lanes too short for a block of their own (under ``shortest`` minutes) go into that goal's biggest
    lane: its block then takes those topics after its own (step 6 fills a block from every task with minutes left).
    Dropped alone they waited for a week that never came: a CHE201 quiz in 5 days got 3 of its 9 topics, each
    other topic one 7-minute lane of its own skill (S5098, 2026-12-10). Lanes outside a goal are left as they are."""
    out = dict(per_lane)
    groups: dict[str, list[str]] = {}
    for k, m in out.items():
        if m > 0 and lanes[k].goal_id:
            groups.setdefault(lanes[k].goal_id, []).append(k)
    for keys in groups.values():
        short = [k for k in keys if out[k] < shortest]
        if not short or len(keys) < 2:
            continue
        into = max(keys, key=lambda k: (out[k], -(lanes[k].end or date.max).toordinal(), k))
        for k in short:
            if k != into:
                out[into], out[k] = out[into] + out[k], 0
    return out


class WeeklyScheduler:
    def __init__(self, graph: KnowledgeGraph):
        self.graph = graph
        self.rules = graph.rules

    def _exam_revision(self, cal: CalendarView, profile: Profile, now: datetime, start: datetime, we: datetime,
                       room: int, slots: "_Slots", day_used: dict[date, int], day_cap: int, item_cap: int,
                       emit: Any, gap_set: Optional[GapSet] = None) -> int:
        """Revision blocks for the registered courses in [start, we) when an exam week overlaps the window
        [exam start - lead_days, exam end). Returns the minutes placed."""
        cfg = exam_revision_settings()
        courses = list(dict.fromkeys(profile.current_courses))
        if not cfg.get("enabled", True) or not courses or room <= 0:
            return 0
        lead = timedelta(days=int(cfg.get("lead_days", 7)))
        exams = [e for e in cal.exam_periods(start, we + lead) if e[2].start - lead < we and e[2].end > start]
        if not exams:
            return 0
        ev_id, ev_title, iv = exams[0]
        lo, hi = max(start, now, iv.start - lead), min(we, iv.end)
        if hi <= lo:
            return 0
        min_m = int(cfg.get("min_minutes", 20))
        total = min(room, int(cal.free_minutes(lo, hi) * float(cfg.get("share", 0.5))))
        if total < min_m:
            return 0
        # split by weakness: each course's share follows its remaining gap (its skills' graduation gaps)
        weak = {c: sum(e.gap for k, e in (gap_set or {}).items() if k in self.graph.course_skills(c))
                if c in self.graph.courses else 0.0 for c in courses}
        tot_w = sum(weak.values())
        courses.sort(key=lambda c: -weak[c])  # weakest first; ties keep registration order
        placed = 0
        backlog = profile.backlog_codes
        for code in courses:
            share = weak[code] / tot_w if tot_w else 1 / len(courses)
            per = max(min_m, min(item_cap, int(total * share)))
            if placed + per > total:
                break
            at = slots.place(per, lo=lo, hi=hi, day_used=day_used, day_cap=day_cap, spread=True)
            if at is None:
                break
            c = self.graph.courses.get(code)
            skill = self.graph.primary_skill(code) if c is not None else None
            title = f"Revise {code}" + (f": {c.title}" if c is not None and getattr(c, "title", None) else "")
            emit("prep", ev_id, f"{title} (for the {ev_title})", "BACKLOG" if code in backlog else "GRADUATION", at,
                 per, "PREP", True, [], [skill] if skill else [],
                 ReasonTrace(goal_id="STREAM_GRADUATION", gap_skill=skill or "untracked",
                             rule_ids=["EXAM_REVISION", f"EVENT:{ev_id}", f"COURSE:{code}"]))
            placed += per
        return placed

    def tasks(self, topic_plan: Any) -> list[Task]:
        """The topics with time left, in topological order, most valuable first (src/skill_set.py ``plan``)."""
        return [Task(j.topic_id, j.study_for, j.stream, j.goal_id, j.importance, j.start, j.due, j.minutes,
                     list(j.prereqs), list(j.skills), j.retry, j.check, dict(j.shares), j.minutes,
                     getattr(j, "prep", False))
                for j in (topic_plan.jobs if topic_plan else [])]

    def typical_minutes(self, cal: CalendarView, now: datetime, weeks: int) -> int:
        """A week's study minutes over the horizon, after the buffer: the pace the weeks to come are planned at."""
        horizon = [week_start(now) + timedelta(days=7 * w) for w in range(weeks)]
        return max(0, int(sum(cal.free_minutes(ws, ws + timedelta(days=7)) for ws in horizon) / max(1, weeks)
                          * (1 - self.rules.buffer_fraction)))

    def schedule(self, cal: CalendarView, profile: Profile, goals: Goals, now: datetime, weeks: int = 2,
                 pinned: list[WeeklyItem] = (), preferences: Any = None, topic_plan: Any = None,
                 mastery: Any = None, gap_set: Optional[GapSet] = None) -> WeeklyPlan:
        """``pinned``: student-edited planner blocks; kept as-is, never moved or re-placed.
        ``preferences``: per-goal weekly hours (goal_hours) and exam_mode; defaults to the calendar view's.
        ``topic_plan``: the topics to study, with minutes and dates. ``mastery`` and ``gap_set``: forgetting and
        course skills, for revision before dated events."""
        prefs = preferences if preferences is not None else cal.prefs
        exam_mode = getattr(prefs, "exam_mode", "default")
        gh = goal_hours(prefs, goals)
        cfg = scheduler_settings()
        today = now.date()
        # a topic the student removed is not planned; what needs it is not held up by it
        rejected = set(getattr(prefs, "rejected_items", ()))
        tasks = [t for t in self.tasks(topic_plan) if t.key not in rejected]
        taken_ids = {p.rec_id for p in pinned}
        items: list[WeeklyItem] = []
        summaries: list[WeekSummary] = []
        unscheduled: list[str] = []
        agg: dict[str, int] = {}
        chunk = self.rules.max_item_minutes
        item_cap = max(10, min(chunk, cal.prefs.max_item_minutes or chunk))
        unit = min(int(cfg["block_unit_minutes"]), cal.prefs.max_item_minutes or 10 ** 6)
        shortest = int(cfg["shortest_block_minutes"])
        per_day = int(cfg["max_blocks_per_task_per_day"])
        hpw = cal.prefs.hours_per_week
        typical = self.typical_minutes(cal, now, weeks)
        by_key = {t.key: t for t in tasks}
        idx = {t.key: i for i, t in enumerate(tasks)}
        # a pinned block on a topic counts as study of that topic from the start, whichever week it is in, and the
        # topic is not started before the block's week: a block the student moved later is where they want that
        # topic to begin ("not Python first": S5098 moved the Python block from today to 18 Dec and the replan put
        # the same topics back on today, 2026-12-10). What needs the topic waits for it as before (prerequisites).
        for p in pinned:
            if p.scheduled_time < now:  # a block already past was never counted here (only the weeks from now)
                continue
            mine = [by_key[k] for k in p.topic_ids if k in by_key]
            for t in mine:
                t.minutes = max(0, t.minutes - p.minutes // len(mine))
                t.start = max(t.start, week_start(p.scheduled_time).date())
        for w in range(weeks):
            ws = week_start(now) + timedelta(days=7 * w)
            we = ws + timedelta(days=7)
            start = max(now, ws)
            label = week_label(ws)
            slots = _Slots(cal.free_slots(start, we))
            free = cal.free_minutes(start, we)
            n = 0
            day_used: dict[date, int] = {}
            weekly_target = int(hpw * 60) if hpw else free
            day_cap = max(45, math.ceil(1.25 * weekly_target / 5))

            def emit(kind, ref_id, title, stream, at, minutes, fmt, active, topics, skills, trace, score=0.0):
                nonlocal n
                n += 1
                while f"r_w{ws.isocalendar()[1]:02d}_{n:03d}" in taken_ids:
                    n += 1
                rec_id = f"r_w{ws.isocalendar()[1]:02d}_{n:03d}"
                taken_ids.add(rec_id)
                items.append(WeeklyItem(
                    rec_id=rec_id, kind=kind, ref_id=ref_id, title=title,
                    stream=stream, week=label, scheduled_time=at, minutes=minutes, format=fmt,
                    active=active, topic_ids=list(topics), skill_ids=list(skills), score=score,
                    reason_trace=trace))

            # 1) student-pinned blocks: fixed inputs (their time is already busy in ``slots``); a pinned block on a
            # topic counts as study of that topic
            def ready(t: Task) -> bool:
                return t.retry or all(waiting(t, by_key[p]) <= 0 for p in t.prereqs if p in by_key)

            def waiting(t: Task, q: Task) -> int:  # minutes of q still to do before t may start (its share)
                if q.check:
                    return 0
                return q.minutes - (q.total - math.ceil(q.total * t.shares.get(q.key, 1.0)))

            def blocker(t: Task) -> Optional[Task]:
                for p in t.prereqs:
                    q = by_key.get(p)
                    if q is not None and waiting(t, q) > 0:
                        if q.start >= we.date():  # not started yet (moved later by the student): t waits for it
                            return None
                        return q if ready(q) else blocker(q)
                return None

            week_pinned = [p.model_copy(update={"week": label}) for p in pinned if start <= p.scheduled_time < we]
            # a block the student added (no plan item, no topic behind it) is a slot: it takes the next topic of the
            # pool, due first and prerequisites first like any block, and is extra time on top of the weekly hours
            own = {p.rec_id for p in week_pinned if not p.topic_ids}
            for i, p in enumerate(week_pinned):
                if p.rec_id not in own:
                    continue
                open_ = [t for t in tasks if t.minutes > 0]
                want = min(open_, key=lambda t: (t.end or date.max, idx[t.key]), default=None)
                pick = want if want is None or ready(want) else blocker(want)
                if pick is not None:
                    week_pinned[i] = p.model_copy(update={
                        "kind": "study", "ref_id": pick.key, "title": f"Study: {self.graph.topics[pick.key].title}",
                        "stream": pick.stream,
                        "topic_ids": [pick.key], "skill_ids": [pick.skill_id],
                        "reason_trace": ReasonTrace(goal_id=pick.goal_id or f"STREAM_{pick.stream}",
                                                    gap_skill=pick.skill_id, rule_ids=["STUDENT_PINNED"])})
            pinned_minutes = sum(p.minutes for p in week_pinned if p.rec_id not in own)
            for p in week_pinned:
                items.append(p)
                if p.rec_id not in own:
                    continue  # counted before the first week
                mine = [by_key[k] for k in p.topic_ids if k in by_key]
                for t in mine:
                    t.minutes = max(0, t.minutes - p.minutes // len(mine))

            # 2) exam prep is a short-term goal: its topics come from the pool below (D186)
            prep_minutes = 0
            # 2b) exam-week revision, unless the student keeps their goal hours through exams
            if exam_mode != "keep_goal_hours":
                prep_minutes += self._exam_revision(cal, profile, now, start, we, free - pinned_minutes - prep_minutes,
                                                    slots, day_used, day_cap, item_cap, emit, gap_set)

            # 2c) check quizzes: a topic studied out but not completed gets a short quiz on it, earliest due first.
            # Only questions complete a topic; a failed quiz brings it back as a retry
            check_minutes = 0
            later: list[tuple[Task, int]] = []  # quizzes the week has no free time left for
            for t in sorted((t for t in tasks if t.check and t.minutes > 0), key=lambda t: (t.end or date.max, t.key)):
                if t.minutes > free - pinned_minutes - prep_minutes - check_minutes:
                    later.append((t, t.minutes))
                    t.minutes = 0  # not studied meanwhile; restored below for the next week
                    continue
                at = slots._place_spread(t.minutes, start, we, day_used, day_cap)
                if at is None:
                    unscheduled.append(f"check:{t.key}")
                    t.minutes = 0  # never studied again in its place: next replan tries the quiz again
                    continue
                emit("check", t.key, f"Check quiz: {self.graph.topics[t.key].title}", t.stream, at, t.minutes, "QUIZ",
                     True, [t.key], [t.skill_id], ReasonTrace(goal_id=t.goal_id or f"STREAM_{t.stream}",
                                                              gap_skill=t.skill_id, rule_ids=["TOPIC_CHECK"]))
                check_minutes += t.minutes
                t.minutes = 0
            prep_minutes += check_minutes

            # 3) hours per task
            buffer = int(round(free * self.rules.buffer_fraction))
            capacity = max(0, free - pinned_minutes - prep_minutes - buffer)
            factor = cal.goal_hours_factor(start, we) if exam_mode == "focus_courses" else 1.0
            alloc: dict[str, int] = {}
            notes: list[str] = []
            # the student's own hours for a goal: exactly those, shared by that goal's tasks by deadline
            for group, minutes in gh.group_minutes.items():
                mine = [t for t in tasks if gh.goal_group.get(t.goal_id or "") == group]
                got, why = allocate(mine, ws.date(), min(capacity, math.floor(minutes * factor)),
                                    math.floor(minutes * factor))
                alloc.update(got)
                notes += why
                capacity -= sum(got.values())
            rest = [t for t in tasks if gh.goal_group.get(t.goal_id or "") not in gh.group_minutes]
            got, why = allocate(rest, ws.date(), capacity, typical)
            if factor < 1.0:  # focus on courses in an exam week: the goals get the week's share of their time
                got = {k: (math.floor(v * factor) if next(t for t in rest if t.key == k).stream in GOAL_STREAMS
                           else v) for k, v in got.items()}
            alloc.update(got)
            notes += why

            # 4) lanes: one skill's topics are one lane; minutes per lane rounded to whole hours
            lanes: dict[str, Task] = {}
            for t in tasks:
                if t.minutes > 0:
                    lane = lanes.get(t.skill_id)
                    if lane is None:
                        lanes[t.skill_id] = Task(t.skill_id, t.skill_id, t.stream, t.goal_id, t.importance, t.start,
                                                 t.end, t.minutes)
                    else:
                        lane.minutes += t.minutes
                        lane.importance = max(lane.importance, t.importance)
                        lane.end = min(filter(None, (lane.end, t.end)), default=None)
            per_lane: dict[str, int] = {}
            for k, m in alloc.items():
                per_lane[by_key[k].skill_id] = per_lane.get(by_key[k].skill_id, 0) + m
            per_lane = whole_units(per_lane, list(lanes.values()), unit)
            per_lane = pool_short_lanes(per_lane, lanes, shortest)

            # 5) blocks, mixed: one block of each lane in deadline order, round after round, each on the least
            # loaded day, at most per_day blocks of a lane a day unless its deadline is close (mixing gives way)
            queues = {k: block_sizes(m, unit) for k, m in per_lane.items() if m >= shortest}
            order = sorted(queues, key=lambda k: (lanes[k].end or date.max, -lanes[k].importance, k))
            close = we.date() + timedelta(days=7)
            lane_day: dict[tuple[str, date], int] = {}
            blocks: list[tuple[datetime, int, str]] = []
            while any(queues[k] for k in order):
                for k in order:
                    if not queues[k]:
                        continue
                    m = queues[k].pop(0)
                    ok = (lambda d, k=k: lane_day.get((k, d), 0) < per_day)
                    at = slots._place_spread(m, start, we, day_used, day_cap, ok)
                    if at is None:  # no free gap holds the whole hour: take the longest gap there is, the rest after
                        fit = slots.longest(start, we, ok)
                        if fit >= shortest and m - fit >= shortest:
                            at = slots._place_spread(fit, start, we, day_used, day_cap, ok)
                            queues[k].insert(0, m - fit)
                            m = fit
                    if at is None and lanes[k].end and lanes[k].end <= close:
                        at = slots._place_spread(m, start, we, day_used, day_cap)
                    if at is None:
                        unscheduled.append(f"study:{k}")
                        queues[k] = []  # the week is full for this lane
                        continue
                    day_used[at.date()] = day_used.get(at.date(), 0) + m
                    lane_day[(k, at.date())] = lane_day.get((k, at.date()), 0) + 1
                    blocks.append((at, m, k))

            # 6) topics into blocks, in time order: a lane's block goes to its earliest-due topic that is ready (every
            # prerequisite done). A topic that is not ready gives its block to the prerequisite holding it up, so
            # A A B C A becomes P P B C Q: the plan never reaches a topic before what it needs
            budget = dict(alloc)

            for at, m, lane in sorted(blocks):
                covered: list[tuple[Task, bool]] = []
                left = m
                while left > 0:
                    open_ = [t for t in tasks if t.minutes > 0 and t.start < we.date()
                             and (budget.get(t.key, 0) > 0 or t.skill_id == lane)]
                    if not open_:
                        break
                    want = min(open_, key=lambda t: (t.skill_id != lane, budget.get(t.key, 0) <= 0,
                                                     t.end or date.max, idx[t.key]))
                    pick = want if ready(want) else blocker(want)
                    if pick is None:
                        break
                    use = min(left, pick.minutes)
                    pick.minutes -= use
                    left -= use
                    budget[want.key] = budget.get(want.key, 0) - use
                    covered.append((pick, pick is not want))
                if not covered:
                    continue
                tops = [t for t, _ in covered]
                first, last = self.graph.topics[tops[0].key], self.graph.topics[tops[-1].key]
                title = f"Study: {first.title}" + (f" (then {last.title})" if len(tops) > 1 else "")
                due = min((t.end for t in tops if t.end), default=None)
                rules = ["DEADLINE_PACE" if due else "SPARE_TIME"]
                if any(sub or lane not in t.skills for t, sub in covered):
                    rules.append("PREREQUISITE_FIRST")
                if due:
                    rules.append(f"DUE:{due.isoformat()}")
                if any(t.retry for t in tops):
                    rules.append("RECENT_FAIL_REMEDIATION")
                head = tops[0]
                emit("study", head.key, title, head.stream, at, m - left, "STUDY", True,
                     list(dict.fromkeys(t.key for t in tops)), [lane],
                     ReasonTrace(goal_id=head.goal_id or f"STREAM_{head.stream}", gap_skill=lane, rule_ids=rules))

            for t, minutes in later:
                t.minutes = minutes
                if w == weeks - 1:
                    unscheduled.append(f"check:{t.key}")

            week_items = [i for i in items if i.week == label]
            by_stream: dict[str, int] = {}
            for k, m in alloc.items():
                by_stream[by_key[k].stream] = by_stream.get(by_key[k].stream, 0) + m
            summaries.append(WeekSummary(
                week=label, free=free,
                budget_minutes={**by_stream, "prep": prep_minutes, "buffer": buffer, "pinned": pinned_minutes},
                scheduled_minutes=sum(i.minutes for i in week_items),
                active_share=round(active_share(week_items), 4), goal_hours_factor=factor, notes=notes))
            for k, v in {"free": free, **by_stream, "prep": prep_minutes, "buffer": buffer,
                         "pinned": pinned_minutes}.items():
                agg[k] = agg.get(k, 0) + v

        items.sort(key=lambda i: (i.scheduled_time, i.rec_id))
        return WeeklyPlan(week=summaries[0].week if summaries else week_label(now),
                          horizon_weeks=[s.week for s in summaries], budget_minutes=agg,
                          active_share=round(active_share(items), 4), items=items, per_week=summaries,
                          unscheduled=sorted(set(unscheduled)))


def active_share(items: list[WeeklyItem]) -> float:
    goal = [i for i in items if i.stream in GOAL_STREAMS]
    total = sum(i.minutes for i in goal)
    if total == 0:
        return 1.0
    return sum(i.minutes for i in goal if i.active) / total
