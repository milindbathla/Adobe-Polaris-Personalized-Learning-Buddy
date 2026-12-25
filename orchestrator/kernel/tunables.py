"""Orchestrator tunables from config/thresholds.yaml (section ``orchestrator``), read once per process."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

THRESHOLDS = Path(__file__).resolve().parents[2] / "config" / "thresholds.yaml"


@lru_cache(maxsize=1)
def _section() -> dict[str, Any]:
    try:
        import yaml
        return (yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8")) or {}).get("orchestrator") or {}
    except Exception:  # noqa: BLE001  missing file or yaml: the code defaults
        return {}


def get(key: str, default: Any) -> Any:
    return _section().get(key, default)
