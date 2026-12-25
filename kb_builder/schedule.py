"""Course Schedule PDF (one term) -> offerings: course, slot, credits, type flags, half-semester mode and
meeting times. Instructor names and emails are dropped at read time and never stored."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

import pdfplumber

from .common import Issues, clean, norm_code, parse_credits

DAY = {"M": "MON", "T": "TUE", "W": "WED", "TH": "THU", "F": "FRI", "S": "SAT", "SA": "SAT", "SU": "SUN"}
MEETING = re.compile(r"\b(Th|Sa|Su|M|T|W|F|S)\s*\(([^)]*)\)")
COMPACT = re.compile(r"\b((?:Th|Sa|Su|M|T|W|F|S)+)\s+(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})")  # "MWF 09:00-10:00"
DAY_TOKEN = re.compile(r"Th|Sa|Su|M|T|W|F|S")
HEADER_KEYS = {"sno": "s. no.", "branch": "branch", "coursename": "course name", "coursecode": "course code",
               "groupname": "group name", "slotname": "slot name", "unitscredits": "units (credits)",
               "coursetype": "course type", "lectureschedule": "lecture schedule",
               "tutorialschedule": "tutorial schedule", "practicalschedule": "practical schedule"}


def canon(h: str) -> str:
    """Header variants ('S. No.', 'S.No.', 'Units(Credits)') -> one key; instructor columns -> 'instructor*'."""
    k = re.sub(r"[^a-z]", "", h.lower())
    return HEADER_KEYS.get(k, "instructor" if k.startswith("instructor") else k)
TIME = re.compile(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")
DROP_COLUMNS = ("instructor",)  # names and emails: not needed by any engine, not stored


def term_from_name(name: str) -> Optional[dict[str, str]]:
    """'Course_Schedule_2026-27-1.pdf' -> 2026-27-I (ODD, starts July 2026, recommender alias 2026-ODD)."""
    m = re.search(r"(\d{4})-(\d{2})-(1|2|I|II)\b", name)
    if not m:
        return None
    y1, sem = int(m.group(1)), m.group(3)
    odd = sem in ("1", "I")
    return {"term": f"{y1}-{m.group(2)}-{'I' if odd else 'II'}", "parity": "ODD" if odd else "EVEN",
            "alias": f"{y1}-ODD" if odd else f"{y1 + 1}-EVEN"}


def parse_meetings(text: str) -> list[dict[str, str]]:
    """'M (EEM117) W (EEM117) 12:00-13:00 ,F (L06) 09:00-10:00' -> one row per day with its time and room."""
    out = []
    if not MEETING.search(text):
        for days, start, end in COMPACT.findall(clean(text)):
            for d in DAY_TOKEN.findall(days):
                out.append({"day": DAY[d.upper()], "start": f"{int(start.split(':')[0]):02d}:{start.split(':')[1]}",
                            "end": f"{int(end.split(':')[0]):02d}:{end.split(':')[1]}", "room": ""})
        return out
    for chunk in re.split(r",(?=\s*(?:Th|Sa|Su|M|T|W|F|S)\s*\()", clean(text)):
        t = TIME.search(chunk)
        if not t:
            continue
        start, end = f"{int(t.group(1)):02d}:{t.group(2)}", f"{int(t.group(3)):02d}:{t.group(4)}"
        for day, room in MEETING.findall(chunk):
            out.append({"day": DAY[day.upper()], "start": start, "end": end, "room": room.strip()})
    return out


def parse_schedule(path: Path, issues: Optional[Issues] = None) -> dict[str, Any]:
    issues = issues or Issues()
    src = f"{path.parent.name}/{path.name}"
    term = term_from_name(path.name)
    if term is None:
        issues.add("ERROR", "schedule_term", f"cannot read the term from {path.name}", src)
        return {"term": None, "offerings": []}
    header: list[str] = []
    rows: list[dict[str, Any]] = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            for tbl in page.extract_tables():
                for r in tbl:
                    cells = [clean(c) for c in r]
                    if cells and re.sub(r"[^a-z]", "", cells[0].lower()) == "sno":
                        header = [canon(c) for c in cells]
                        continue
                    if not header or not any(cells):
                        continue
                    rec = dict(zip(header, cells))
                    if not re.match(r"^\d+$", rec.get("s. no.", "")):
                        if rows:  # wrapped continuation of the row above
                            for k in ("course name", "lecture schedule", "tutorial schedule", "practical schedule"):
                                if rec.get(k):
                                    rows[-1]["_raw"][k] = (rows[-1]["_raw"].get(k, "") + " " + rec[k]).strip()
                        continue
                    rows.append({"_raw": {k: v for k, v in rec.items() if not k.startswith(DROP_COLUMNS)},
                                 "page": pno})
    offerings = []
    for r in rows:
        raw = r["_raw"]
        code_raw = raw.get("course code", "")
        if not code_raw:
            issues.add("WARN", "schedule_row", f"row {raw.get('s. no.')} has no course code", f"{src}#p{r['page']}")
            continue
        ctype = raw.get("course type", "")
        flags, _, mode = ctype.partition("/")
        cr = parse_credits(raw.get("units (credits)", ""))
        offerings.append({
            "code": norm_code(code_raw), "code_raw": code_raw, "title": raw.get("course name", ""),
            "branch": raw.get("branch", ""), "slot": raw.get("slot name", "") or None,
            "group": raw.get("group name", "") or None, "credits": cr.as_dict() if cr else None,
            "course_types": [t.strip() for t in flags.split(",") if t.strip()],
            "mode": (mode.strip() or "REGULAR").upper(),
            "meetings": {k.split()[0]: parse_meetings(raw.get(k, ""))
                         for k in ("lecture schedule", "tutorial schedule", "practical schedule") if raw.get(k)},
            **term, "source": {"file": src, "page": r["page"]},
        })
    return {**term, "file": src, "offerings": offerings}
