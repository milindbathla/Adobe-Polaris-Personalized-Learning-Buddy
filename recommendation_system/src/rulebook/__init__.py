"""UG rulebook verification for recommendation plans.

The UG Manual's rules (``kb.rule``, seeded from data/ug_rules.json; D35) are compiled into checkable formulas (``loader``), evaluated
against a plan model built from the KB, the student's record and the plan (``model``, ``checker``), and their
violations are fed back to the semester solver as nogoods (``feedback``; see ``ReplanOrchestrator``).

Design follows two papers:
  * VeriPlan (Lee et al., CHI 2025): an LLM/solver planner, a rule translator whose output is verified before use,
    per-rule flexibility (hard/soft, weights), a model checker that returns the violated rules, and a bounded
    refine loop that feeds the violations back to the planner (3 iterations).
  * Plan-Then-Verify (Benedykciuk et al., Applied Sciences 16(21):10828, 2026): feasibility is checked by a separate,
    deterministic, bounded verifier grounded in a documented knowledge base, with a structured error taxonomy,
    between plan synthesis and execution.
"""
from __future__ import annotations

from typing import Any, Optional

from .checker import (ERROR, NOT_EVALUATED, PASS, SKIPPED, VIOLATED, WAIVED, Repair, RuleResult, RulebookChecker,
                      RulebookReport, Witness)
from .loader import DEFAULT_RULEBOOK, Rulebook, RulebookUnavailable, cached_rulebook, load_rulebook, rulebook_from_db
from .model import PlanModel
from .settings import RuleSettings, Waiver, parse_settings, parse_waivers, validate_settings, validate_waivers

__all__ = ["DEFAULT_RULEBOOK", "ERROR", "NOT_EVALUATED", "PASS", "SKIPPED", "VIOLATED", "WAIVED", "PlanModel",
           "Repair", "RuleResult", "RuleSettings", "Rulebook", "RulebookChecker", "RulebookReport", "RulebookUnavailable",
           "Waiver", "Witness", "cached_rulebook", "check_plan", "load_rulebook", "parse_settings", "parse_waivers",
           "rulebook_from_db", "validate_settings", "validate_waivers"]


def check_plan(graph, profile, semester_plan, preferences=None, rulebook: Optional[Rulebook] = None,
               extra_facts: Optional[dict[str, Any]] = None, only: Optional[set[str]] = None) -> RulebookReport:
    """Verify one semester plan for one student, using the KB's rulebook configuration."""
    cfg = graph.rules.rulebook
    rb = rulebook or cached_rulebook()
    model = PlanModel(graph, profile, rb, semester_plan, credit_unit_factor=cfg.credit_unit_factor,
                      capabilities=frozenset(cfg.capabilities), extra_facts=dict(extra_facts or {}))
    prefs_extra = (preferences.model_extra or {}) if preferences is not None else {}
    prof_extra = profile.model_extra or {}
    settings = parse_settings(getattr(preferences, "rule_settings", None) or prefs_extra.get("rule_settings"))
    waivers = parse_waivers(prof_extra.get("rule_waivers"))
    return RulebookChecker(rb).check(model, settings, waivers, only=only)
