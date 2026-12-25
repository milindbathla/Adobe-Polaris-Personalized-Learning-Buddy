"""Resume parsing: redacted lines -> sections and items, each mapped to KB skills and career signals in Postgres.
Every claim is self-declared (skill file section 9): a linked output cannot be inspected offline."""
from __future__ import annotations

import re
from typing import Any

import psycopg

from . import similarity as SIM
from .models import ResumeExtraction, ResumeItem

HEADINGS: list[tuple[str, re.Pattern[str]]] = [
    ("education", re.compile(r"^(education|academic (details|qualifications?|background)|scholastic)", re.I)),
    ("projects", re.compile(r"^((key |academic |technical |personal )?projects?|project work)", re.I)),
    ("experience", re.compile(r"^((work |professional )?experience|internships?|employment|industrial training)", re.I)),
    ("por", re.compile(r"^(positions? of responsibility|por|leadership|responsibilit(y|ies))", re.I)),
    ("skills", re.compile(r"^((technical |key |core )?skills|technologies|tools|programming languages|"
                          r"skills (and|&) (tools|interests))", re.I)),
    ("achievements", re.compile(r"^(achievements?|awards?|honou?rs|accomplishments|scholarships?)", re.I)),
    ("activities", re.compile(r"^((extra[- ]?curricular|co[- ]?curricular) (activities)?|activities|"
                              r"hobbies|interests|volunteering|clubs)", re.I)),
]
BULLET = re.compile(r"^\s*(?:[-*•●▪‣⁃>]|\d+[.)])\s*")
DATE = re.compile(r"\b(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*)?(?:19|20)\d\d\b"
                  r"(?:\s*(?:-|–|to)\s*(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*)?"
                  r"(?:(?:19|20)\d\d|present|now|ongoing))?", re.I)
OUTPUT_HINT = re.compile(r"\[link\]|\b(github|gitlab|repo(sitory)?|demo|deployed|published|paper|app store|"
                         r"play store|kaggle|website)\b", re.I)


def _heading(line: str) -> str | None:
    s = line.strip().rstrip(":").strip()
    if len(s) > 60 or BULLET.match(line):
        return None
    for name, pat in HEADINGS:
        if pat.match(s):
            return name
    return None


def split_items(lines: list[str]) -> list[tuple[str, str]]:
    """(section, item text). A bullet starts an item; a non-bullet line continues the open item, except in the
    skills section where every line is its own item."""
    items: list[tuple[str, str]] = []
    section = "other"
    for ln in lines:
        h = _heading(ln)
        if h:
            section = h
            continue
        text = BULLET.sub("", ln).strip()
        if not text:
            continue
        starts = bool(BULLET.match(ln)) or section == "skills" or not items or items[-1][0] != section
        if starts:
            items.append((section, text))
        else:
            items[-1] = (section, items[-1][1] + " " + text)
    return items


def parse(c: psycopg.Connection, lines: list[str], *, max_signals: int = 3) -> ResumeExtraction:
    out = ResumeExtraction()
    by_skill: dict[str, dict[str, Any]] = {}
    for section, text in split_items(lines):
        if section == "education":
            continue  # grades come from the gradesheet; school names are not needed
        item = ResumeItem(section=section, text=text[:600], dates=[m.group(0) for m in DATE.finditer(text)],
                          has_output_link=bool(OUTPUT_HINT.search(text)))
        hits = SIM.mentions(c, text, ["skill"])
        item.skills = [{"concept_ref": h["concept_ref"], "engine_id": h["engine_id"], "label": h["label"],
                        "matched": h["matched"]} for h in hits]
        for h in item.skills:
            by_skill.setdefault(h["concept_ref"], {**h, "sections": []})
            if section not in by_skill[h["concept_ref"]]["sections"]:
                by_skill[h["concept_ref"]]["sections"].append(section)
        if section in ("por", "activities", "experience"):
            item.signals = [{"concept_ref": s["concept_ref"], "label": s["label"], "score": round(float(s["score"]), 4)}
                            for s in SIM.match(c, text, ["signal"], top_n=max_signals, anchor_kinds=["signal"])]
        out.items.append(item)
    out.skills = sorted(by_skill.values(), key=lambda s: s["label"].lower())
    if not out.items:
        out.warnings.append("No projects, experience, roles or skills were recognised; you can add them by hand.")
    return out
