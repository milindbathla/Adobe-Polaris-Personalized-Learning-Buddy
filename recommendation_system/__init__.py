"""Polaris recommendation system.

Layout (mirrors ``calander object/``)::

    README.md                  architecture and usage
    data/                      bundled knowledge base
    src/                       implementation
    tests/                     pytest suite
    test_results/              local JSON reports for mapped suites
    run_recommender.py         launcher

The public API is re-exported here so ``from recommendation_system import ...`` works.
"""
from .src import (
    EVENT_STAGES, GoalSwitchError, GraphIntegrityError, JSONGraphLoader, JSONStore, KnowledgeGraph,
    PlanDiff, PlanValidator, RecommendationEngine, ReplanOrchestrator, ReplanResult, ValidationReport,
    atomic_write_json, compute_plan_diff, switch_primary_goal,
)

__all__ = [
    "EVENT_STAGES", "GoalSwitchError", "GraphIntegrityError", "JSONGraphLoader", "JSONStore", "KnowledgeGraph",
    "PlanDiff", "PlanValidator", "RecommendationEngine", "ReplanOrchestrator", "ReplanResult",
    "ValidationReport", "atomic_write_json", "compute_plan_diff", "switch_primary_goal",
]
