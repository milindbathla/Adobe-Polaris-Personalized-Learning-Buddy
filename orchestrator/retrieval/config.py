"""Retrieval tunables from config/thresholds.yaml (CLAUDE.md 5), read once per process."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
THRESHOLDS = REPO / "config" / "thresholds.yaml"


@lru_cache(maxsize=1)
def thresholds() -> dict[str, Any]:
    return yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["retrieval"]


def get(path: str) -> Any:
    """``get("resolve.margin")`` -> 0.10."""
    node: Any = thresholds()
    for part in path.split("."):
        node = node[part]
    return node
