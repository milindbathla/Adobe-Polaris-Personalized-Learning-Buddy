"""DOAA academic calendar PDF -> dated events per term, with date sanity checks (the stated weekday must
match the date, and the date must fall inside its term's window)."""
from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

import pdfplumber

from .common import Issues, clean

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"], 1)}
DATE = re.compile(r"\b(Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})(?:\s*,\s*(\d{4}))?",
                  re.I)
WEEKDAY = re.compile(r"\(([A-Za-z]{3,5})(?:\s*[-–]\s*([A-Za-z]{3,5}))?\)")
DOW = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
KINDS = [("recess", "BREAK"), ("grade submission", "GRADES"), ("grade", "GRADES"),
         ("pre-registration", "PRE_REGISTRATION"), ("add-drop", "ADD_DROP"), ("add drop", "ADD_DROP"),
         ("mid semester", "MID_SEM_EXAM"), ("mid-semester", "MID_SEM_EXAM"), ("end semester", "END_SEM_EXAM"),
         ("end-semester", "END_SEM_EXAM"), ("make-up", "MAKEUP_EXAM"), ("classes commence", "CLASSES_START"),
         ("classes end", "CLASSES_END"), ("dropping", "DROP_DEADLINE"), ("registration", "REGISTRATION"),
         ("grade", "GRADES"), ("break", "BREAK"), ("vacation", "BREAK"), ("holiday", "HOLIDAY")]


def kind_of(activity: str) -> str:
    a = activity.lower()
    return next((k for key, k in KINDS if key in a), "OTHER")


def term_window(label: str) -> Optional[tuple[date, date, str, str]]:
    """'SEMESTER 2026-27-II' -> (window start, window end, term id, alias)."""
    m = re.search(r"(\d{4})-(\d{2})-(I{1,2})", label)
    if m:
        y1 = int(m.group(1))
        if m.group(3) == "I":
            return date(y1, 7, 1), date(y1, 12, 31), f"{y1}-{m.group(2)}-I", f"{y1}-ODD"
        return date(y1, 12, 1), date(y1 + 1, 5, 31), f"{y1}-{m.group(2)}-II", f"{y1 + 1}-EVEN"
    m = re.search(r"SUMMER\s+TERM\s+(\d{4})", label, re.I)
    if m:
        y = int(m.group(1))
        return date(y, 5, 1), date(y, 7, 31), f"{y}-SUMMER", f"{y}-SUMMER"
    return None


def parse_dates(text: str, window: Optional[tuple[date, date]] = None) -> list[date]:
    """A date without a year takes the cell's stated year, else the year that puts it inside the term window."""
    found = DATE.findall(text)
    if not found:
        return []
    year = next((int(y) for _, _, y in reversed(found) if y), None)
    out = []
    for mon, day, y in found:
        m, d = MONTHS[mon[:3].lower()], int(day)
        try:
            if y or year:
                out.append(date(int(y) if y else year, m, d))
            elif window:
                cands = [date(yy, m, d) for yy in {window[0].year, window[1].year}]
                out.append(min(cands, key=lambda c: 0 if window[0] <= c <= window[1] else 1))
        except ValueError:
            continue
    return out


def parse_calendar(path: Path, issues: Optional[Issues] = None) -> dict[str, Any]:
    issues = issues or Issues()
    src = f"{path.parent.name}/{path.name}"
    events: list[dict[str, Any]] = []
    terms: list[dict[str, Any]] = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            for tbl in page.extract_tables():
                cols: list[Optional[tuple]] = []
                activity = ""
                for r in tbl:
                    cells = [clean(c) for c in r]
                    if cells and cells[0].upper().startswith("EVENTS"):
                        cols = [term_window(c) if c else None for c in cells]
                        for w in cols:
                            if w and not any(t["term"] == w[2] for t in terms):
                                terms.append({"term": w[2], "alias": w[3], "window": [w[0].isoformat(),
                                                                                       w[1].isoformat()]})
                        continue
                    if not cols or not any(cells):
                        continue
                    if cells[0]:
                        activity = cells[0]
                    audience = next((c for c in cells[1:3] if c and not DATE.search(c)), "")
                    for i, c in enumerate(cells):
                        w = cols[i] if i < len(cols) else None
                        if not w or not c:
                            continue
                        ds = parse_dates(c, (w[0], w[1]))
                        if not ds:
                            if c.strip() not in ("--", "-"):
                                issues.add("INFO", "calendar_no_date", f"{activity!r} / {w[2]}: {c!r}", f"{src}#p{pno}")
                            continue
                        start, end = min(ds), max(ds)
                        ev = {"term": w[2], "term_alias": w[3], "activity": activity, "kind": kind_of(activity),
                              "audience": audience or None, "start": start.isoformat(), "end": end.isoformat(),
                              "raw": c, "source": {"file": src, "page": pno}}
                        _check(ev, c, w, issues, src, pno)
                        events.append(ev)
    return {"file": src, "terms": terms, "events": events}


def _check(ev: dict[str, Any], raw: str, w: tuple, issues: Issues, src: str, pno: int) -> None:
    start, end = date.fromisoformat(ev["start"]), date.fromisoformat(ev["end"])
    lo, hi = w[0] - timedelta(days=45), w[1] + timedelta(days=45)
    flags = []
    if ev["kind"] != "BREAK" and not (lo <= start <= hi and lo <= end <= hi):
        flags.append(f"date outside the {w[2]} window ({ev['start']}..{ev['end']})")
    m = WEEKDAY.search(raw)
    if m and m.group(1).lower()[:4].rstrip("s") in {k[:4] for k in DOW} | {"thur"}:
        want = DOW.get(m.group(1).lower(), DOW.get(m.group(1).lower()[:3]))
        if want is not None and start.weekday() != want:
            flags.append(f"stated weekday {m.group(1)} but {start.isoformat()} is a {start.strftime('%a')}")
    if flags:
        ev["quality_flags"] = flags
        for f in flags:
            issues.add("WARN", "calendar_date", f"{ev['activity']!r} ({w[2]}): {f}; raw {raw!r}", f"{src}#p{pno}")
