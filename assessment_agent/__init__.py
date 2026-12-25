"""Assessment agent: LLM-curated items, deterministic validation and signals.

Implements docs/"Assessment Design LLM Curation, Evaluation Parameters and Signals.pdf"
for the Adobe PS (docs/Adobe.pdf). Module map:

    config          env-driven LLM settings (LiteLLM) + placeholder engine constants
    taxonomy        skills, goals, goal-skill targets, Bloom, layers, formats, assessment types
    profile         survey form fields -> StudentProfile, gaps, conflicts, pooled Beta priors
    knowledge_base  grounding chunks (KB file or built-in skill outlines)
    blueprint       deterministic cells: skill x Bloom x difficulty x format x count
    prompts         versioned prompts (generation, solver, Bloom classifier, audit, pairwise)
    llm_client      LiteLLM wrapper with retries, JSON parsing, usage accounting
    generator       grounded generation -> Item
    schemas         item / rubric-criterion schema and parsing
    validator       validation gate (format, key, Bloom, grounding, layers, dedupe, code tests)
    difficulty      Bradley-Terry pairwise ranking -> difficulty_b0
    signals         BKT, Elo, p_hat, noisy-AND, blame, mastery, calibration, half-life, Brier
    export          questions.csv, rubrics.csv, blueprint.csv, summary.json
    pipeline        end-to-end run
"""

__version__ = "0.1.0"
