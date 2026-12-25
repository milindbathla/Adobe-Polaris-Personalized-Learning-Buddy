"""Parse the goal-taxonomy prerequisite-map workbooks (xls/*.xls[xm]) into plain records.

Two layouts exist (docs/assessment_non_course_evidence.md 3.1):
  older  - Global, Competitive: importance 5 / 4 / 3 edges, skill groups as free text, demonstrations and (Global)
           resources in Source topics.
  newer  - Creative, T1, Topic_Correlation: Hard / Recommended edges with AND / OR groups, per-goal skill ids,
           exact source labels; Creative keeps scope and demonstrations in its numbered goal tabs.
Only source sheets are read (Goal summary, Source topics, Edge rules, Method, Study flow for the wave check,
Creative's goal tabs). Columns are found by header text, not position. Every id is namespaced by source key, since
topic ids repeat across workbooks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .xlsx import read_workbook

SOURCE_SHEETS = {"Goal summary", "Source topics", "Edge rules", "Method", "Study flow"}
_GOAL_TAB = re.compile(r"^\d{2} ")
_REF_ID = re.compile(r"\bREF\d+\b")
_ITEM_SPLIT = re.compile(r"\n\s*\n\s*\d+\.\s*")  # "A [tag]\nnote\n\n2. B [tag]\nnote\nurl"


@dataclass
class Goal:
    id: str
    code: str
    name: str
    note: str
    ord: int


@dataclass
class TopicRec:
    id: str
    goal_id: str
    code: str
    title: str
    skill_label: str
    workbook_skill_id: Optional[str]
    scope: str
    subtopics: str
    demonstration: str
    resources: list[dict]
    ord: int
    extra: dict = field(default_factory=dict)


@dataclass
class Edge:
    id: str
    goal_id: str
    prereq: str
    target: str
    strength: int
    hard_group: Optional[str]
    enabled: bool
    rationale: str
    route_note: str
    evidence_basis: str
    reference_ids: list[str]
    ord: int


@dataclass
class Reference:
    id: str
    title: str
    url: str
    note: str
    accessed: str
    ord: int


@dataclass
class Workbook:
    source_key: str
    path: Path
    family: str
    goals: list[Goal]
    topics: list[TopicRec]
    edges: list[Edge]
    references: list[Reference]
    study_flow: dict[str, tuple[Optional[int], Optional[int]]]  # topic id -> (hard wave, suggested wave)
    warnings: list[str] = field(default_factory=list)


def _int(s: str) -> Optional[int]:
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return None


def _resources(kind: str, cell: str) -> list[dict]:
    cell = (cell or "").strip()
    if not cell or cell in ("—", "-"):
        return []
    out = []
    for item in _ITEM_SPLIT.split(cell):
        parts = [p.strip() for p in item.split("\n") if p.strip()]
        if not parts:
            continue
        url = next((p for p in parts if p.startswith("http")), None)
        text = [p for p in parts if p != url]
        out.append({"kind": kind, "title": text[0] if text else "", "note": " / ".join(text[1:]), "url": url})
    return out


def parse(path: Path, source_key: str) -> Workbook:
    sheets = read_workbook(path, only=lambda n: n in SOURCE_SHEETS or bool(_GOAL_TAB.match(n)))
    newer = any("Skill ID" in r for r in sheets["Source topics"].table("Goal ID")[:1])
    ns = lambda x: f"{source_key}:{x}"  # noqa: E731
    wb = Workbook(source_key, path, "newer" if newer else "older", [], [], [], [], {})

    for i, g in enumerate(sheets["Goal summary"].table("Goal ID")):
        code = g["Goal ID"]
        name = re.sub(rf"^{re.escape(code)}\s+", "", g.get("Goal", ""))  # older names repeat the id: "01 UPSC ..."
        wb.goals.append(Goal(ns(code), code, name, g.get("Applicability notes") or g.get("Coverage") or "", i))

    tabs: dict[str, dict[str, str]] = {}  # Creative: topic code -> scope / demonstration from the goal tabs
    for name, sh in sheets.items():
        if _GOAL_TAB.match(name):
            for r in sh.table("Study order"):
                if r.get("Topic ID"):
                    tabs[r["Topic ID"]] = r

    for i, t in enumerate(sheets["Source topics"].table("Goal ID")):
        code = t["Topic ID"]
        if newer:
            tab = tabs.get(code, {})
            rec = TopicRec(ns(code), ns(t["Goal ID"]), code, t.get("Exact topic token", ""),
                           t.get("Exact skill label", ""), ns(t["Skill ID"]) if t.get("Skill ID") else None,
                           tab.get("Scope / when to learn", ""), t.get("Original topic cell", ""),
                           tab.get("Demonstrate readiness", ""), [], i,
                           {k: v for k, v in (("workbook_cell", t.get("Workbook cell")),
                                              ("parsing_note", t.get("Parsing note"))) if v})
        else:
            res = []
            for kind, col in (("guided_course", "Guided courses"), ("video", "Videos"),
                              ("article", "Articles / Docs"), ("practice", "Practice / Other")):
                res += _resources(kind, t.get(col, ""))
            rec = TopicRec(ns(code), ns(t["Goal ID"]), code, t.get("Topic", ""), t.get("Skill group", ""), None,
                           t.get("Scope", ""), t.get("Included subtopics", ""), t.get("Readiness demonstration", ""),
                           res, i)
        wb.topics.append(rec)

    known = {t.code for t in wb.topics}
    for i, e in enumerate(sheets["Edge rules"].table("Edge ID")):
        if e.get("Prerequisite ID") not in known or e.get("Target ID") not in known:
            wb.warnings.append(f"edge {e.get('Edge ID')}: unknown topic id, skipped")
            continue
        if newer:
            strength = _int(e.get("Strength (5 or 4)")) or (5 if e.get("Tier") == "Hard" else 4)
            enabled = e.get("Enabled (1/0)", "1") not in ("0", "0.0")
            group = ns(e.get("AND / OR group") or e["Edge ID"]) if strength == 5 else None
            rationale, route, basis = e.get("Reason", ""), e.get("Applicable scope", ""), e.get("Evidence basis", "")
            refs = sorted(set(_REF_ID.findall(e.get("Reference IDs", ""))))
        else:
            strength = _int(e.get("Importance (1–5)")) or 3
            enabled = e.get("Enabled (Yes/No)", "Yes").lower() != "no"
            group = ns(e["Edge ID"]) if strength == 5 else None  # each essential link is its own AND group
            rationale, route, basis = e.get("Rationale", ""), e.get("Route note", ""), e.get("Source", "")
            refs = []
        if strength not in (3, 4, 5):
            wb.warnings.append(f"edge {e['Edge ID']}: strength {strength} outside 3..5, skipped")
            continue
        wb.edges.append(Edge(ns(e["Edge ID"]), ns(e["Goal ID"]), ns(e["Prerequisite ID"]), ns(e["Target ID"]),
                             strength, group, enabled, rationale, route, basis, [ns(r) for r in refs], i))

    for i, r in enumerate(sheets["Method"].table("Area")):
        if r.get("Area") == "Reference" and r.get("Item"):
            parts = [p.strip() for p in r.get("Definition / limitation / source", "").split(" | ")]
            accessed = next((p.removeprefix("Accessed ").strip() for p in parts if p.startswith("Accessed")), "")
            url = next((p for p in parts if p.startswith("http")), "")
            rest = [p for p in parts if p and p != url and not p.startswith("Accessed")]
            wb.references.append(Reference(ns(r["Item"]), rest[0] if rest else "", url, " ".join(rest[1:]),
                                           accessed, i))

    for r in sheets["Study flow"].table("Goal ID"):
        tid = r.get("Topic ID")
        if not tid:
            continue
        if newer:
            wb.study_flow[ns(tid)] = (_int(r.get("Earliest hard wave")), _int(r.get("Suggested wave")))
        else:
            wb.study_flow[ns(tid)] = (None, _int(r.get("Dependency wave")))
    return wb
