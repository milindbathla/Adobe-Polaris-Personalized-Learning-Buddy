"""Skills (chat_agent_plan.md section 4): one folder per skill, ``skills/<name>/SKILL.md``.

Front matter (YAML between ``---`` lines):
    name         the skill's id, same as the folder
    description  what the model sees in the index: WHEN to load the skill and WHY
    tools        the tools loading it unlocks (gateway names, or this service's chat.* tools)

The body is returned by ``load_skill`` and stays in the conversation. Only the index is always in the prompt.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

SKILLS_DIR = Path(__file__).resolve().parent / "skills"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    tools: tuple[str, ...]
    body: str


def parse(text: str, where: str = "") -> Skill:
    if not text.startswith("---"):
        raise ValueError(f"{where}: SKILL.md must start with a --- front matter block")
    _, front, body = text.split("---", 2)
    meta = yaml.safe_load(front) or {}
    for k in ("name", "description", "tools"):
        if k not in meta:
            raise ValueError(f"{where}: front matter needs {k!r}")
    return Skill(name=str(meta["name"]), description=" ".join(str(meta["description"]).split()),
                 tools=tuple(meta["tools"] or ()), body=body.strip())


class SkillLibrary:
    def __init__(self, root: Path = SKILLS_DIR):
        self.skills: dict[str, Skill] = {}
        for p in sorted(root.glob("*/SKILL.md")):
            s = parse(p.read_text(encoding="utf-8"), str(p))
            if s.name != p.parent.name:
                raise ValueError(f"{p}: name {s.name!r} must match its folder")
            self.skills[s.name] = s

    def get(self, name: str) -> Optional[Skill]:
        return self.skills.get(name)

    def index(self) -> str:
        return "\n".join(f"- {s.name}: {s.description}" for s in self.skills.values())

    def tools_of(self, names: list[str]) -> list[str]:
        out: list[str] = []
        for n in names:
            s = self.skills.get(n)
            for t in (s.tools if s else ()):
                if t not in out:
                    out.append(t)
        return out
