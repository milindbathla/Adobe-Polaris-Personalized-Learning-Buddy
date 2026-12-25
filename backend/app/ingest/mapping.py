"""Workbook topic -> canonical non-course skill + course links + evidence class
(docs/assessment_non_course_evidence.md 3.3, 3.4).

The proposer here is rule-based (data/seed/goal_workbooks/mapping_rules.json); an LLM proposer can replace it
behind ``propose``. Either way the code checks below decide what is written: course skills must exist in the KB,
weights are normalised to sum to 1, the evidence class must be one of A B C D F N. Overrides
(mapping_overrides.json) replace rule results before the checks. The output is final: no review status (D14).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .workbooks import TopicRec

REPO = Path(__file__).resolve().parents[3]
CONFIG_DIR = REPO / "data" / "seed" / "goal_workbooks"
EVIDENCE_CLASSES = ("A", "B", "C", "D", "F", "N")


@dataclass
class Rules:
    course: dict[str, re.Pattern]
    evidence: list[tuple[str, re.Pattern]]
    short_title_words: int
    overrides: dict[str, dict]

    @classmethod
    def load(cls, config_dir: Path = CONFIG_DIR) -> "Rules":
        r = json.loads((config_dir / "mapping_rules.json").read_text(encoding="utf-8"))
        ov_path = config_dir / "mapping_overrides.json"
        ov = json.loads(ov_path.read_text(encoding="utf-8")).get("overrides", {}) if ov_path.exists() else {}
        return cls({k: re.compile(v, re.I) for k, v in r["course_links"].items()},
                   [(c, re.compile(p, re.I)) for c, p in r["evidence_class"]], int(r.get("short_title_words", 3)), ov)


@dataclass
class Mapping:
    topic_id: str
    noncourse_skill_id: str
    course_links: list[dict]
    evidence_class: str
    warnings: list[str] = field(default_factory=list)


def normalise_label(label: str) -> str:
    s = label.lower().replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s)).strip()


def noncourse_skill_id(label: str) -> str:
    """Canonical id: same normalised label -> same skill, in any goal or workbook."""
    norm = normalise_label(label) or "unlabelled"
    slug = norm.replace(" ", "_")
    if len(slug) > 56:  # keep ids short and still unique per label
        slug = slug[:48].rstrip("_") + "_" + hashlib.sha1(norm.encode()).hexdigest()[:7]
    return "nc_" + slug


def propose(t: TopicRec, rules: Rules) -> tuple[list[str], str]:
    """Rule proposal: course skill ids matched on the topic title (the skill label only for very short titles),
    and the evidence class."""
    hits = [k for k, rx in rules.course.items() if rx.search(t.title)]
    if not hits and len(t.title.split()) <= rules.short_title_words:
        hits = [k for k, rx in rules.course.items() if rx.search(t.skill_label)]
    ev = "A" if hits else next((c for c, rx in rules.evidence if rx.search(t.title)), "A")
    return hits, ev


def map_topic(t: TopicRec, rules: Rules, kb_skills: set[str]) -> Mapping:
    hits, ev = propose(t, rules)
    links = [{"skill_id": s, "weight": 1.0} for s in hits]
    nc = noncourse_skill_id(t.skill_label)
    o = rules.overrides.get(t.id, {})
    if "course_links" in o:
        links = [dict(x) for x in o["course_links"]]
    ev = o.get("evidence_class", ev)
    nc = o.get("noncourse_skill_id", nc)
    m = Mapping(t.id, nc, [], ev)
    kept = []
    for x in links:
        if x.get("skill_id") in kb_skills and float(x.get("weight", 0)) > 0:
            kept.append({"skill_id": x["skill_id"], "weight": float(x["weight"])})
        else:
            m.warnings.append(f"{t.id}: course link {x.get('skill_id')!r} dropped (not in the KB or weight <= 0)")
    total = sum(x["weight"] for x in kept)
    m.course_links = [{"skill_id": x["skill_id"], "weight": round(x["weight"] / total, 4)} for x in kept]
    if m.course_links:
        m.evidence_class = "A"  # a course-linked topic is assessed through course-grounded items
    if m.evidence_class not in EVIDENCE_CLASSES:
        m.warnings.append(f"{t.id}: evidence class {m.evidence_class!r} invalid, set to A")
        m.evidence_class = "A"
    return m


def goal_merge_targets(merges: dict[str, str], profiles: set[str], survey_codes: set[str]
                       ) -> tuple[dict[str, Optional[str]], list[str]]:
    """Validate goal merges: ``g_*`` must be a KB goal profile, ``survey:<code>`` a known survey goal code."""
    out, warnings = {}, []
    for goal, target in merges.items():
        ok = (target in profiles) or (target.startswith("survey:") and target.split(":", 1)[1] in survey_codes)
        out[goal] = target if ok else None
        if not ok:
            warnings.append(f"goal {goal}: merge target {target!r} not found; stored as null")
    return out, warnings
