"""Important Senate Decisions PDF -> a dated change log. Titles only (the PDFs carry no rule text), so
entries are context for "what changed when", never rules an engine enforces."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any, Optional

import pdfplumber

from .common import Issues, clean

DEPT_NAMES = {"aerospace": "AE", "biological sciences": "BSBE", "bsbe": "BSBE", "chemical engineering": "CHE",
              "chemistry": "CHM", "civil": "CE", "computer science": "CSE", "cse": "CSE", "cognitive": "CGS",
              "management": "DOMS", "economic": "ECO", "electrical": "EE", "earth sciences": "ES", "humanities": "HSS",
              "mechanical": "ME", "materials science": "MSE", "mathematics": "MTH", "physics": "PHY",
              "space, planetary": "SPASE", "spase": "SPASE", "sustainab": "SEE", "design": "DES",
              "intelligent systems": "IS", "statistics and data science": "SDS", "photonics": "PSE"}
TOPICS = [("template", "COURSE_TEMPLATE"), ("minor", "MINOR"), ("dual degree", "DUAL_DEGREE"),
          ("double major", "DOUBLE_MAJOR"), ("credit limit", "CREDIT_LIMIT"), ("credit", "CREDITS"),
          ("mooc", "MOOC_NPTEL"), ("nptel", "MOOC_NPTEL"), ("open elective", "OPEN_ELECTIVE"),
          ("academic calendar", "ACADEMIC_CALENDAR"), ("summer term", "SUMMER_TERM"), ("cpi", "CPI"),
          ("ugarc", "UGARC"), ("basket", "BASKET"), ("seat", "ADMISSIONS"), ("phd", "PHD"), ("manual", "MANUAL")]
CODES = re.compile(r"\b(AE|BSBE|CE|CHE|CHM|CSE|ES|ME|MSE|MTH|PHY|HSS|ECO|EE|SPASE|DOMS|CGS)\b")


def meeting_dates(text: str) -> tuple[Optional[str], Optional[str]]:
    """'05, 06-01-2026' -> 2026-01-05 .. 2026-01-06; '12, 13-03-2026'; '17,18-07-2025'."""
    m = re.search(r"(\d{1,2})\s*,\s*(\d{1,2})\s*-\s*(\d{1,2})\s*-\s*(\d{4})", text)
    if m:
        d1, d2, mo, y = map(int, m.groups())
        return date(y, mo, d1).isoformat(), date(y, mo, d2).isoformat()
    m = re.search(r"(\d{1,2})\s*-\s*(\d{1,2})\s*-\s*(\d{4})", text)
    if m:
        d, mo, y = map(int, m.groups())
        return date(y, mo, d).isoformat(), date(y, mo, d).isoformat()
    return None, None


def parse_senate(path: Path, issues: Optional[Issues] = None) -> dict[str, Any]:
    issues = issues or Issues()
    src = f"{path.parent.name}/{path.name}"
    items: list[dict[str, Any]] = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            for tbl in page.extract_tables():
                for r in tbl:
                    cells = [clean(c) for c in r]
                    if not any(cells) or cells[0].lower().startswith("sl"):
                        continue
                    if not re.match(r"^\d+\.?$", cells[0]):
                        if items and cells[-1]:
                            items[-1]["description"] = (items[-1]["description"] + " " + cells[-1]).strip()
                        continue
                    start, end = meeting_dates(cells[2] if len(cells) > 2 else "")
                    if start is None:
                        issues.add("WARN", "senate_date", f"item {cells[0]} has no readable meeting date: {cells[2:3]}",
                                   f"{src}#p{pno}")
                    items.append({"serial": int(cells[0].rstrip(".")), "meeting": cells[1] if len(cells) > 1 else "",
                                  "meeting_start": start, "meeting_end": end,
                                  "item": cells[3] if len(cells) > 3 else "",
                                  "level": cells[4] if len(cells) > 4 else "", "description": cells[-1],
                                  "source": {"file": src, "page": pno}})
    for it in items:
        d = it["description"].lower()
        depts = {v for k, v in DEPT_NAMES.items() if k in d} | set(CODES.findall(it["description"]))
        it["departments"] = sorted(depts)
        it["topics"] = sorted({v for k, v in TOPICS if k in d})
        it["kind"] = "CHANGE_LOG"  # context only: the PDFs carry titles, not rule text
    return {"file": src, "items": items}
