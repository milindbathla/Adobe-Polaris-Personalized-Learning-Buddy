"""Loads SKILL.md files and serves them section by section.

Skills are the single source of guidance for each kind of LLM call:
  assessment-design  item writing
  llm-judge          marking open answers against rubric criteria

Each call gets only the sections it needs (least context per call, Adobe PS section 5), and each
file's content hash is part of the prompt version logged with items and verdicts, so a change to a
skill is traceable to what it produced. Override a skill's path with ASSESSMENT_SKILL_PATH /
JUDGE_SKILL_PATH.
"""
from __future__ import annotations

import hashlib
import os
import re
from functools import lru_cache
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parent / "skills"
_ENV_OVERRIDE = {"assessment-design": "ASSESSMENT_SKILL_PATH", "llm-judge": "JUDGE_SKILL_PATH"}

# Sections each call receives.
GENERATION_SECTIONS = ("Division of labour", "Grounding", "Skill fidelity", "Bloom levels", "Format rules",
                       "Distractors and error layers", "Hints", "Explanations", "Time budgets", "Difficulty",
                       "Self-check before returning")
JUDGE_SECTIONS = ("Role and limits", "Evidence standard", "Equivalence and tolerance", "Using the anchors",
                  "Layers and the failing step", "Confidence", "Consistency self-check")


def skill_path(skill: str = "assessment-design") -> str:
    env = _ENV_OVERRIDE.get(skill)
    return (os.getenv(env) if env else None) or str(SKILLS_DIR / skill / "SKILL.md")


@lru_cache(maxsize=8)
def _load(path: str) -> tuple[str, dict[str, str]]:
    text = Path(path).read_text(encoding="utf-8")
    body = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)  # drop YAML frontmatter
    secs: dict[str, str] = {}
    for part in re.split(r"(?m)^## ", body)[1:]:
        head, _, rest = part.partition("\n")
        secs[head.strip()] = rest.strip()
    return hashlib.sha1(text.encode()).hexdigest()[:8], secs


def skill_hash(skill: str = "assessment-design") -> str:
    return _load(skill_path(skill))[0]


def sections(names: tuple[str, ...], skill: str = "assessment-design") -> str:
    _, secs = _load(skill_path(skill))
    missing = [n for n in names if n not in secs]
    if missing:
        raise KeyError(f"{skill} SKILL.md is missing sections {missing}; found {list(secs)}")
    return "\n\n".join(f"## {n}\n{secs[n]}" for n in names)
