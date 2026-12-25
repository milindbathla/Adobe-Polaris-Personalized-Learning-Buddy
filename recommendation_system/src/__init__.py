"""Recommendation System source package.

See ``recommendation_system/README.md`` for architecture and usage.
"""
from .graph import GraphIntegrityError, JSONGraphLoader, KnowledgeGraph
from .pipeline import RecommendationEngine
from .plandiff import PlanDiff, compute_plan_diff
from .replan import EVENT_STAGES, GoalSwitchError, ReplanOrchestrator, ReplanResult, switch_primary_goal
from .storage import JSONStore, atomic_write_json
from .validator import PlanValidator, ValidationReport

__all__ = [
    "EVENT_STAGES", "GoalSwitchError", "GraphIntegrityError", "JSONGraphLoader", "JSONStore", "KnowledgeGraph",
    "PlanDiff", "PlanValidator", "RecommendationEngine", "ReplanOrchestrator", "ReplanResult",
    "ValidationReport", "atomic_write_json", "compute_plan_diff", "switch_primary_goal",
]
