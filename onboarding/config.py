"""Onboarding configuration: tunables from config/thresholds.yaml (`onboarding:`) and the question bank in flow.yaml.
Both are read once per process; tests can pass their own dicts to the service instead."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
THRESHOLDS = REPO / "config" / "thresholds.yaml"
FLOW = HERE / "flow.yaml"
ALIASES = REPO / "data" / "seed" / "onboarding" / "skill_aliases.json"


@lru_cache(maxsize=None)
def thresholds() -> dict[str, Any]:
    return yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["onboarding"]


@lru_cache(maxsize=None)
def flow() -> dict[str, Any]:
    return yaml.safe_load(FLOW.read_text(encoding="utf-8"))
