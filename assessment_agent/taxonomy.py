"""Fixed vocabularies: Bloom levels, layers, formats, assessment types (from the assessment-design doc).

Skills and goals are not fixed any more: they are the recommender's skills and goal profiles, read from Postgres
into the skill catalogue (catalog.py, decision D33). The survey's eight skill areas only map survey answers onto
those skills at onboarding (data/student_state/survey_to_state.py).
"""
from __future__ import annotations

from dataclasses import dataclass

# --- Bloom (revised taxonomy) ---------------------------------------------
BLOOM: dict[int, str] = {1: "Remember", 2: "Understand", 3: "Apply", 4: "Analyze", 5: "Evaluate", 6: "Create"}


def bloom_band(level: int) -> str:
    """Low = 1-2, Mid = 3-4, High = 5-6."""
    return "low" if level <= 2 else ("mid" if level <= 4 else "high")


# Goal target 1 needs Low band, 2 needs Mid, 3 needs High.
TARGET_TO_BAND = {1: "low", 2: "mid", 3: "high"}

# --- Error layers ---------------------------------------------------------
LAYERS: dict[str, str] = {
    "L1": "Comprehension: misread what is asked",
    "L2": "Concept: picked the wrong principle or model",
    "L3": "Formulation: right principle, wrong setup",
    "L4": "Execution: maths, algebra or code went wrong",
    "L5": "Reporting: units, rounding, format",
}

# --- Formats ---------------------------------------------------------------
FORMATS = ("mcq_4", "numeric", "short_text", "code", "staged", "rubric_task")
KEYED_FORMATS = {"mcq_4", "numeric", "staged"}
JUDGED_FORMATS = {"short_text", "rubric_task"}


def guess_c(fmt: str) -> float:
    """1/k for k-option MCQ, 0 for numeric, code and open answers."""
    if fmt.startswith("mcq_"):
        return 1.0 / int(fmt.split("_")[1])
    return 0.0


# --- Assessment types --------------------------------------------------------
@dataclass(frozen=True)
class AssessmentType:
    name: str
    bloom_min: int
    bloom_max: int
    items_min: int
    items_max: int
    context: str  # value logged in attempt.context
    description: str
    max_item_time_s: int = 600  # time budget per item (SKILL.md "Time budgets"); enforced by the validator


ASSESSMENT_TYPES: dict[str, AssessmentType] = {
    "warmup": AssessmentType("warmup", 1, 3, 2, 3, "warm-up",
                             "Embedded warm-up diagnostic when a skill's module first opens; replaces the prior.", 180),
    "check_level": AssessmentType("check_level", 1, 3, 3, 6, "check-my-level",
                                  "Optional 'Check my level' run, per chosen skill.", 180),
    "practice": AssessmentType("practice", 2, 4, 4, 8, "practice",
                               "Practice set inside a module; runs until the mastery gate or wheel-spin fires.", 600),
    # D79: the app's quiz. Same shape as module practice, but its own type so "practice" in the app (practice sets,
    # never mastery) and a quiz (always mastery evidence) are never mixed up in attempts or reports
    "quiz": AssessmentType("quiz", 2, 4, 4, 8, "quiz",
                           "A quiz the student takes from the Quizzes tab; it counts towards mastery.", 600),
    "review": AssessmentType("review", 1, 3, 2, 3, "review",
                             "Spaced review when predicted recall falls below the review threshold.", 180),
    "checkpoint": AssessmentType("checkpoint", 2, 5, 15, 25, "checkpoint",
                                 "Timed, mixed-skill quiz every 2 weeks, aligned with the roadmap week.", 300),
    "goal_mastery": AssessmentType("goal_mastery", 4, 6, 1, 3, "mock",
                                   "Goal-level mastery: timed mock, project with rubric, or mock interview.", 3600),
}
