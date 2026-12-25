"""Runtime configuration.

LLM settings come only from environment variables (Adobe PS section 5):
LLM_MODEL, LLM_API_KEY, LLM_API_BASE, EMBEDDING_MODEL. Nothing is hard-coded
except the default in .env.example. Every other constant below is a
placeholder from the assessment-design doc, to be re-tuned by grid search on
real logs ("Calibration without simulation").
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


try:  # the repository's one .env (D53), whatever the working directory
    import envfile
except ImportError:  # imported without the repository root on sys.path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import envfile

envfile.load()


@dataclass(frozen=True)
class LLMSettings:
    model: str | None = field(default_factory=lambda: os.getenv("LLM_MODEL"))
    # Optional fallback chain (comma-separated, preferred first). Falls back to LLM_MODEL.
    models: list[str] = field(default_factory=lambda: [m.strip() for m in (
        os.getenv("LLM_MODELS") or os.getenv("LLM_MODEL") or "").split(",") if m.strip()])
    api_key: str | None = field(default_factory=lambda: os.getenv("LLM_API_KEY"))
    # Optional pool for rotation: comma-separated. Falls back to LLM_API_KEY.
    api_keys: list[str] = field(default_factory=lambda: [k.strip() for k in (
        os.getenv("LLM_API_KEYS") or os.getenv("LLM_API_KEY") or "").split(",") if k.strip()])
    # Optional separate chain for validation, judging and difficulty ranking (doc open decision:
    # generator and validator from different model families, so their errors are not correlated).
    validator_models: list[str] = field(default_factory=lambda: [m.strip() for m in (
        os.getenv("LLM_VALIDATOR_MODELS") or "").split(",") if m.strip()])
    validator_api_keys: list[str] = field(default_factory=lambda: [k.strip() for k in (
        os.getenv("LLM_VALIDATOR_API_KEYS") or "").split(",") if k.strip()])
    # Thinking budget hint for reasoning models (litellm maps it per provider); empty = provider default.
    reasoning_effort: str | None = field(default_factory=lambda: os.getenv("LLM_REASONING_EFFORT", "low") or None)
    api_base: str | None = field(default_factory=lambda: os.getenv("LLM_API_BASE") or None)
    embedding_model: str | None = field(default_factory=lambda: os.getenv("EMBEDDING_MODEL") or None)
    timeout_s: float = float(os.getenv("LLM_TIMEOUT_S", "90"))
    max_retries: int = int(os.getenv("LLM_MAX_RETRIES", "4"))
    # Generation is creative; judge / validator calls run at temperature 0 (doc step 5).
    gen_temperature: float = float(os.getenv("LLM_GEN_TEMPERATURE", "0.7"))
    max_workers: int = int(os.getenv("LLM_MAX_WORKERS", "4"))

    def for_validation(self) -> "LLMSettings":
        """Settings for the validator / judge client; same as generation unless LLM_VALIDATOR_MODELS is set."""
        from dataclasses import replace

        if not self.validator_models:
            return self
        return replace(self, model=self.validator_models[0], models=self.validator_models,
                       api_keys=self.validator_api_keys or self.api_keys)

    def require(self) -> None:
        if not self.model:
            raise RuntimeError("LLM_MODEL is not set (e.g. gemini/gemini-2.5-flash). See .env.example.")
        if not self.api_keys:
            raise RuntimeError("LLM_API_KEY (or LLM_API_KEYS) is not set. See .env.example.")


# ---------------------------------------------------------------------------
# Engine constants (all placeholders from the doc, tuned later by grid search)
# ---------------------------------------------------------------------------

# Evidence weight w = e * h * k * j
RAPID_GUESS_FRACTION = 0.10      # rapid_guess_s = 10% of expected_time_s
HINT_FACTOR = 0.5                # h = 0.5 ** hints_requested
LOW_CONF_CORRECT_FACTOR = 0.5    # k = 0.5 for a correct answer at confidence 1
JUDGE_DISAGREE_FACTOR = 0.5      # j = 0.5 when the two judge runs disagree

# Elo (Pelanek 2016: a = 1, b = 0.05)
ELO_A = 1.0
ELO_B = 0.05
SECONDARY_SKILL_SHARE = 0.3      # 0.7 primary / 0.3 secondary

# BKT
BKT_T = 0.10
BKT_S_CONCEPTUAL = 0.05
BKT_S_CALCULATION = 0.10
BKT_G_CAP = 0.30
BKT_G_MIN = 0.10                 # guess floor inside BKT only (Elo keeps c = 0 for open formats)
BKT_P_MIN, BKT_P_MAX = 0.001, 0.999
P_MASTERY_BAR = 0.95

# Mastery moving average
MASTERY_ALPHA = 0.20
MASTERY_TAU = 0.85
TIME_CREDIT_SLOW = 0.7           # f when answer took > 1.5x expected time
TIME_CREDIT_LIMIT = 1.5

# Prediction blend p_hat = omega * p_IRT + (1 - omega) * p_BKT
BLEND_OMEGA = 0.5

# Confidence (certainty-based marking)
CONF_CLAIMED_P = {1: 0.55, 2: 0.73, 3: 0.90}
CBM_MARKS = {1: (1, 0), 2: (2, -2), 3: (3, -6)}  # (if correct, if wrong)

# Learning / wheel-spin
LEARNING_WINDOW = 10
WHEEL_SPIN_ATTEMPTS = 10
WHEEL_SPIN_STREAK = 3

# Prior pooling (virtual answers n_k)
PRIOR_WEIGHT_SUBJECT = 2.0
PRIOR_WEIGHT_GRADE = 5.0
GRADE_DECAY_PER_YEAR = 0.8
PRIOR_WEIGHT_PREREQ = 1.0
PRIOR_PREREQ_FACTOR = 0.8
GRADE_VALUE = {"A": 0.85, "B": 0.70, "C": 0.55, "D": 0.40, "E": 0.25, "F": 0.25}
# The survey is no longer read here (D33): its self-reports reach the prior through the recommender's mastery,
# weighted by assessment.priors in config/thresholds.yaml.

# Item generation / validation
MAX_STEM_CHARS = 1200
MAX_OPTION_CHARS = 300
MCQ_KEY_LENGTH_RATIO = 1.15       # key may be at most 15% (+5 chars) longer than the longest distractor
MAX_HINTS = 3
DEDUPE_THRESHOLD = 0.85          # word-trigram Jaccard at or above this = a repeated question
NUMERIC_REL_TOL = 0.02          # max grading tolerance for student numeric answers
KEY_CHECK_REL_TOL = 0.005       # the checker's blind answer must match the key this closely (writer.py)
DIFFICULTY_BAND_LOGIT = {"easy": -1.0, "medium": 0.0, "hard": 1.0}
ENABLE_CODE_EXEC = os.getenv("ASSESS_ENABLE_CODE_EXEC", "0") == "1"
CODE_EXEC_TIMEOUT_S = 10
# How many of a code item's unit tests the student sees as worked samples (and can run); the rest stay hidden.
VISIBLE_CODE_TESTS = int(os.getenv("ASSESS_VISIBLE_CODE_TESTS", "2"))
CODE_EXEC_MEMORY_MB = int(os.getenv("ASSESS_CODE_EXEC_MEMORY_MB", "512"))  # sandbox memory cap (POSIX rlimit)

PROMPT_VERSION = "v1.3"  # v1.3: solution written before the key; solver grades ambiguity severity

_THRESHOLDS = Path(__file__).resolve().parent.parent / "config" / "thresholds.yaml"
_VALIDATION_DEFAULTS = {"min_items_for_replan": 3, "bank_exemplars": 3, "writer_max_rounds": 6, "writer_max_tokens": 4096, "checker_max_tokens": 2048}


def _validation_settings() -> dict:
    """assessment.validation from config/thresholds.yaml (CLAUDE.md 5); defaults if the file or key is absent."""
    try:
        import yaml

        data = yaml.safe_load(_THRESHOLDS.read_text(encoding="utf-8")) or {}
        return {**_VALIDATION_DEFAULTS, **((data.get("assessment") or {}).get("validation") or {})}
    except (OSError, ImportError):
        return dict(_VALIDATION_DEFAULTS)


_V = _validation_settings()
MIN_ITEMS_FOR_REPLAN = int(_V["min_items_for_replan"])      # C14: fewer answered items do not trigger a replan
WRITER_MAX_ROUNDS = int(_V["writer_max_rounds"])            # write, check, rewrite the missing ones, at most this often
WRITER_MAX_TOKENS = int(_V["writer_max_tokens"])            # one question-writing call
CHECKER_MAX_TOKENS = int(_V["checker_max_tokens"])          # one blind-check call
BANK_EXEMPLARS = int(_V["bank_exemplars"])                  # bank questions each written question is built from
