"""Read-only adapter over ``calendar.json`` (schema owned by the Calendar Object).

The recommendation system only needs: free slots, goal_hours_factor, HARD
events with prep requirements, and dated links for urgency.  If the
calendar file carries a precomputed ``free_slots`` list it is used as-is;
otherwise free time = preference study windows minus BUSY events.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional

from .candidates import DeadlineLink
from .models import Preferences

_EXAM_TITLE = re.compile(r"\b(mid|end)[- ]?sem(ester)?\b.*\bexam", re.I)

_DAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
_INACTIVE = {"CANCELLED", "COMPLETED", "MISSED", "RESCHEDULED"}


def parse_tz(spec: str) -> timezone:
    m = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", spec.strip())
    if not m:
        return timezone.utc
    sign = 1 if m.group(1) == "+" else -1
    return timezone(sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3))))


def _dt(value, tz) -> datetime:
    d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=tz)


def is_planner_block(ev: dict) -> bool:
    return ev.get("type") == "STUDY_BLOCK" and ev.get("source") == "PLANNER"


def is_pinned(ev: dict) -> bool:
    """A planner block the student has touched: lock raised, edited (version > 1, the
    Calendar Object bumps it on every update) or taken over by the student. A study block the student
    created (a revision series, D68) is theirs too: the planner keeps it, counts it in the week's study
    budget and tracks it like its own blocks."""
    if ev.get("type") == "STUDY_BLOCK" and ev.get("created_by") == "STUDENT":
        return True
    return is_planner_block(ev) and (
        ev.get("lock", "FLEXIBLE") != "FLEXIBLE" or int(ev.get("version", 1)) > 1
        or ev.get("created_by") == "STUDENT")


def study_block_event_id(rec_id: str, plan_version: int) -> str:
    return f"evt_study_{rec_id}_v{plan_version}"


def parse_study_block_event_id(event_id: str) -> Optional[tuple[str, int]]:
    m = re.fullmatch(r"evt_study_(.+)_v(\d+)", event_id)
    return (m.group(1), int(m.group(2))) if m else None


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime

    @property
    def minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)


def subtract(base: list[Interval], busy: Iterable[Interval]) -> list[Interval]:
    out = sorted(base, key=lambda i: i.start)
    for b in sorted(busy, key=lambda i: i.start):
        nxt = []
        for f in out:
            if b.end <= f.start or b.start >= f.end:
                nxt.append(f)
                continue
            if f.start < b.start:
                nxt.append(Interval(f.start, b.start))
            if b.end < f.end:
                nxt.append(Interval(b.end, f.end))
        out = nxt
    return [i for i in out if i.minutes > 0]


def week_label(d: datetime | date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def week_start(d: datetime) -> datetime:
    day = d - timedelta(days=d.weekday())
    return day.replace(hour=0, minute=0, second=0, microsecond=0)


class CalendarView:
    def __init__(self, calendar: Optional[dict], preferences: Preferences):
        self.raw = calendar or {}
        self.prefs = preferences
        self.tz = parse_tz(preferences.timezone)
        self.events = [e for e in self.raw.get("active_events", []) if e.get("status", "SCHEDULED") not in _INACTIVE]

    # -- occurrences --------------------------------------------------------
    def occurrences(self, ev: dict, start: datetime, end: datetime) -> list[Interval]:
        s, e = _dt(ev["start"], self.tz), _dt(ev["end"], self.tz)
        if ev.get("all_day"):
            s = s.replace(hour=0, minute=0, second=0)
            e = e.replace(hour=23, minute=59, second=59) if e.time() == time(0, 0) or e <= s else e
        rrule = ev.get("rrule")
        if not rrule:
            return [Interval(s, e)] if s < end and e > start else []
        parts = dict(p.split("=", 1) for p in rrule.upper().split(";") if "=" in p)
        freq = parts.get("FREQ", "WEEKLY")
        byday = [_DAYS[d[-2:]] for d in parts.get("BYDAY", "").split(",") if d[-2:] in _DAYS]
        until = _dt(parts["UNTIL"][:8], self.tz) + timedelta(days=1) if "UNTIL" in parts else None
        count = int(parts["COUNT"]) if "COUNT" in parts else None
        dur = e - s
        out, n = [], 0
        day = s
        while day < end and (until is None or day < until) and (count is None or n < count):
            if freq == "DAILY" or (freq == "WEEKLY" and (day.weekday() in byday if byday else day.weekday() == s.weekday())):
                n += 1
                if day + dur > start:
                    out.append(Interval(day, day + dur))
            day += timedelta(days=1)
        return out

    def _is_planner_block(self, ev: dict) -> bool:
        return is_planner_block(ev)

    def busy(self, start: datetime, end: datetime) -> list[Interval]:
        """BUSY time. Unpinned planner blocks are excluded (they are being replanned);
        student-pinned planner blocks count as busy."""
        out = []
        for ev in self.events:
            if ev.get("busy", "BUSY") != "BUSY" or (is_planner_block(ev) and not is_pinned(ev)):
                continue
            out.extend(self.occurrences(ev, start, end))
        return out

    def done_study_minutes(self) -> dict[str, float]:
        """Study minutes the student marked done, per topic (a block on several topics is shared evenly): progress
        the skill object counts beside tested mastery."""
        out: dict[str, float] = {}
        for ev in self.events:
            topics = (ev.get("links") or {}).get("topic_ids") or []
            if ev.get("type") != "STUDY_BLOCK" or ev.get("status") != "DONE" or not topics:
                continue
            minutes = ev.get("actual_minutes") or (_dt(ev["end"], self.tz) - _dt(ev["start"], self.tz)).total_seconds() / 60
            for tid in topics:
                out[tid] = out.get(tid, 0.0) + minutes / len(topics)
        return out

    def pinned_blocks(self, start: datetime, end: datetime) -> list[dict]:
        """Student-edited planner blocks that start inside ``[start, end)``."""
        out = [ev for ev in self.events if is_pinned(ev) and ev.get("status", "SCHEDULED") == "SCHEDULED"
               and start <= _dt(ev["start"], self.tz) < end]
        return sorted(out, key=lambda e: (_dt(e["start"], self.tz), e["event_id"]))

    def _pinned_minutes(self, start: datetime, end: datetime) -> int:
        return sum(int((_dt(e["end"], self.tz) - _dt(e["start"], self.tz)).total_seconds() // 60)
                   for e in self.pinned_blocks(start, end))

    # -- free time ------------------------------------------------------------
    def free_slots(self, start: datetime, end: datetime) -> list[Interval]:
        if "free_slots" in self.raw:
            slots = [Interval(_dt(f["start"], self.tz), _dt(f["end"], self.tz)) for f in self.raw["free_slots"]]
            clipped = [Interval(max(i.start, start), min(i.end, end)) for i in slots
                       if i.end > start and i.start < end and min(i.end, end) > max(i.start, start)]
            pinned = [Interval(_dt(e["start"], self.tz), _dt(e["end"], self.tz))
                      for e in self.pinned_blocks(start - timedelta(days=1), end)]
            return subtract(clipped, pinned)
        windows = []
        day = start.astimezone(self.tz).replace(hour=0, minute=0, second=0, microsecond=0)
        while day < end:
            for w in self.prefs.study_windows:
                if day.weekday() in w.days:
                    hs, ms = map(int, w.start.split(":"))
                    he, me = map(int, w.end.split(":"))
                    ws, we = day.replace(hour=hs, minute=ms), day.replace(hour=he, minute=me)
                    ws, we = max(ws, start), min(we, end)
                    if we > ws:
                        windows.append(Interval(ws, we))
            day += timedelta(days=1)
        return subtract(windows, self.busy(start, end))

    def free_minutes(self, start: datetime, end: datetime) -> int:
        """Study capacity: open free time plus time already in student-pinned blocks,
        capped by hours_per_week (the cap never drops below what the student pinned)."""
        pinned = self._pinned_minutes(start, end)
        total = sum(i.minutes for i in self.free_slots(start, end)) + pinned
        if self.prefs.hours_per_week is not None:
            weeks = (end - start).total_seconds() / (7 * 86400)
            total = min(total, max(pinned, int(self.prefs.hours_per_week * 60 * weeks)))
        return total

    def goal_hours_factor(self, start: datetime, end: datetime) -> float:
        factor = 1.0
        for ev in self.events:
            f = (ev.get("impact") or {}).get("goal_hours_factor")
            if f is None or f >= 1.0:
                continue
            if self.occurrences(ev, start, end):
                factor = min(factor, float(f))
        return factor

    _EXAM_SUBTYPES = ("MID_SEM_EXAM", "END_SEM_EXAM")

    def exam_periods(self, start: datetime, end: datetime) -> list[tuple[str, str, Interval]]:
        """Institute exam weeks (mid-sem / end-sem ACADEMIC events) overlapping [start, end):
        (event_id, title, interval), earliest first."""
        out = []
        for ev in self.events:
            if ev.get("type") != "ACADEMIC":
                continue
            title = str(ev.get("title", ""))
            if ev.get("subtype") not in self._EXAM_SUBTYPES and not _EXAM_TITLE.search(title):
                continue
            for iv in self.occurrences(ev, start, end):
                out.append((str(ev["event_id"]), title, iv))
        return sorted(out, key=lambda x: (x[2].start, x[0]))

    # -- HARD events & deadlines ------------------------------------------
    def deadlines(self) -> list[DeadlineLink]:
        out = []
        for ev in self.events:
            if ev.get("lock") != "HARD" or self._is_planner_block(ev):
                continue
            links = ev.get("links") or {}
            out.append(DeadlineLink(
                event_id=ev["event_id"], start=_dt(ev["start"], self.tz),
                lead_days=int((ev.get("prep") or {}).get("lead_days") or 0),
                topic_ids=tuple(links.get("topic_ids") or ()), skill_ids=tuple(links.get("skill_ids") or ()),
                course_code=links.get("course_code")))
        return out

    def event_ids(self) -> set[str]:
        return {e["event_id"] for e in self.raw.get("active_events", [])}

    def event_start(self, event_id: str) -> Optional[datetime]:
        for e in self.events:
            if e["event_id"] == event_id:
                return _dt(e["start"], self.tz)
        return None
