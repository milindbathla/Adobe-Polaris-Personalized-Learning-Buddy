"""Small-sample shrinkage of a tested mastery value (RC5, docs/SIMULATION_OPEN_PROBLEMS.md).

BKT moves fast: 1 of 10 right sent programming from 0.5 to 0.05, and 5 of 6 sent maths from 0.05 to 0.93 (CHE_MBA_Y1).
A value backed by ``n`` answered items is blended with the estimate it replaces, as if that estimate were worth
``pseudo_items`` items: p' = (n * p + k * prior) / (n + k). With many items the test value wins; with a handful it
moves part of the way. ``pseudo_items: 0`` turns it off. Settings: ``mastery.small_sample`` in
config/thresholds.yaml.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional


def small_sample_settings() -> dict[str, Any]:
    try:
        import yaml
        cfg = yaml.safe_load((Path(__file__).resolve().parents[2] / "config" / "thresholds.yaml")
                             .read_text(encoding="utf-8")) or {}
        return dict(((cfg.get("mastery") or {}).get("small_sample")) or {})
    except Exception:  # noqa: BLE001  no config: the defaults below
        return {}


def shrink(p: float, prior: Optional[float], n: float, settings: Optional[dict[str, Any]] = None,
           n_total: Optional[float] = None) -> float:
    """``n``: items behind this value; ``n_total``: all items on the skill. From ``until_items`` (the D65 cap's
    min_items, 20) the evidence counts as enough and the value is taken as sent."""
    cfg = small_sample_settings() if settings is None else settings
    k = float(cfg.get("pseudo_items", 8)) if cfg.get("enabled", True) else 0.0
    if prior is None or k <= 0 or n < 0 or (n_total if n_total is not None else n) >= float(cfg.get("until_items", 20)):
        return p
    return round((n * float(p) + k * float(prior)) / (n + k), 4)
