"""End-to-end simulation harness for the learning buddy (python -m simulation.run / inspect / compare).

Runs the real stack (onboarding -> orchestrator -> agent gateway -> recommender -> calendar) against the configured
DATABASE_URL and LLM, with the assessment engine disabled, and writes every step to an append-only run directory
under ``simulation_runs/``. See simulation/README.md.
"""
