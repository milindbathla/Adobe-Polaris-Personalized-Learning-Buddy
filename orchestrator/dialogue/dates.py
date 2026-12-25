"""Date words to a date, for onboarding's free-text answers (parse_date_text), and the day format the kernel prints.
The chat agent passes exact dates itself (chat_agent/), so nothing else reads date words.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                          "dec"])}
DAYS = {d: i for i, d in enumerate(["mon", "tue", "wed", "thu", "fri", "sat", "sun"])}
MAX_AHEAD_DAYS = 120  # 7.4.2


def fmt_day(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b} {d.year}"


@dataclass
class DateParse:
    value: Optional[date] = None
    passed: bool = False
    options: list[date] = field(default_factory=list)
    reason: str = ""
    time: Optional[str] = None  # "HH:MM"


def parse_date_text(text: Optional[str], today: date) -> DateParse:
    if not text:
        return DateParse(reason="MISSING")
    t = text.lower().strip()
    t = re.sub(r"^(on|for|by|this coming)\s+", "", t)
    tm = re.search(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)\b", t)  # "6:30pm" and "6.30pm"
    hhmm = None
    if tm:
        h = int(tm.group(1)) % 12 + (12 if tm.group(3) == "pm" else 0)
        hhmm = f"{h:02d}:{tm.group(2) or '00'}"
    else:  # "Saturday evening at 6", "at 9 tomorrow": no am/pm, so the part of day (or a small hour) decides
        tm = re.search(r"\bat (\d{1,2})(?:[:.](\d{2}))?\b(?!\s*(?:st|nd|rd|th|days?|weeks?|min))", t)
        if tm and int(tm.group(1)) <= 23:
            h = int(tm.group(1))
            if h < 12 and (re.search(r"\b(evening|night|afternoon|tonight)\b", t) or
                           (h < 8 and not re.search(r"\bmorning\b", t))):
                h += 12
            hhmm = f"{h:02d}:{tm.group(2) or '00'}"
        else:
            tm = None
    if re.search(r"\b(now|right now|today|tonight)\b", t):
        return DateParse(value=today, time=hhmm)
    if "tomorrow" in t:
        return DateParse(value=today + timedelta(days=1), time=hhmm)
    m = re.search(r"\bin (\d+) days?\b", t)
    if m:
        return DateParse(value=today + timedelta(days=int(m.group(1))), time=hhmm)
    if re.search(r"\b(this )?weekend\b", t):
        sat = today + timedelta(days=(5 - today.weekday()) % 7)
        return DateParse(value=sat, time=hhmm)
    if "next week" in t:
        return DateParse(value=today + timedelta(days=7 - today.weekday()), time=hhmm)
    m = re.search(r"\b(next\s+)?(mon|tue|wed|thu|fri|sat|sun)[a-z]*\b", t)
    if m and not re.search(r"\d", t.replace(tm.group(0), "") if tm else t):
        delta = (DAYS[m.group(2)] - today.weekday()) % 7
        if m.group(1):
            delta = delta + 7 if delta < 7 else delta
        return DateParse(value=today + timedelta(days=delta), time=hhmm)
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    day = mon = year = None
    if m:
        year, mon, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.search(r"\b(\d{1,2})(st|nd|rd|th)?\s+(of\s+)?([a-z]{3})[a-z]*\.?(\s+(\d{4}))?", t) or \
            re.search(r"\b([a-z]{3})[a-z]*\.?\s+(\d{1,2})(st|nd|rd|th)?(,?\s+(\d{4}))?", t)
        if m and m.re.pattern.startswith("\\b(\\d"):
            day, mon, year = int(m.group(1)), MONTHS.get(m.group(4)), int(m.group(6)) if m.group(6) else None
        elif m:
            day, mon, year = int(m.group(2)), MONTHS.get(m.group(1)), int(m.group(5)) if m.group(5) else None
    if not (day and mon):
        return DateParse(reason="UNPARSED")
    try:
        if year:
            d = date(year, mon, day)
            if d < today:
                return DateParse(passed=True, options=_options_for(day, mon, today), reason="PASSED")
            return DateParse(value=d, time=hhmm)
        d = date(today.year, mon, day)
    except ValueError:
        return DateParse(reason="INVALID")
    if d >= today:
        if (d - today).days > MAX_AHEAD_DAYS:
            return DateParse(options=[d] + _options_for(day, mon, today, skip=d), reason="FAR")
        return DateParse(value=d, time=hhmm)
    nxt = date(today.year + 1, mon, day)
    if (nxt - today).days > MAX_AHEAD_DAYS:  # 7.4.1 and 7.4.2: passed, next occurrence too far -> ask
        return DateParse(passed=True, options=_options_for(day, mon, today, skip=None), reason="PASSED")
    return DateParse(value=nxt, time=hhmm)


def _options_for(day: int, mon: int, today: date, skip: Optional[date] = None) -> list[date]:
    """Flow B: same day of the month, soonest coming, and the next occurrence of the stated date."""
    out: list[date] = []
    y, m = today.year, today.month
    for _ in range(3):
        try:
            c = date(y, m, day)
            if c >= today:
                out.append(c)
                break
        except ValueError:
            pass
        m, y = (1, y + 1) if m == 12 else (m + 1, y)
    for yy in (today.year, today.year + 1):
        try:
            c = date(yy, mon, day)
            if c >= today and c not in out:
                out.append(c)
                break
        except ValueError:
            pass
    return [o for o in out if o != skip][:2]
