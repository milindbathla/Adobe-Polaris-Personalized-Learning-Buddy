"""Runs a service's ASGI app with uvicorn, reloading it when its code or config changes (local development).

Used by ``python -m agent_gateway`` and ``python -m orchestrator``: an edit to any engine's code or to
config/thresholds.yaml restarts the service by itself, so nobody has to stop and start it by hand. Only code folders
and config/ are watched. The data folders are not: the calendar writes JSON on every edit, and watching them would
restart the service constantly. A change to .env still needs a manual restart. ``--no-reload`` turns this off.
"""
from __future__ import annotations

import os
from pathlib import Path

import envfile

ROOT = Path(__file__).resolve().parent

# every package a service imports at runtime, plus the shared config
WATCH = ["agent_gateway", "orchestrator", "assessment_agent", "recommendation_system/src", "calander object/src",
         "onboarding", "backend/app", "config"]


def serve(app: str, host: str, port: int, reload: bool = True) -> None:
    """``app`` is the factory's import path, e.g. ``agent_gateway.app:create_app`` (uvicorn needs a path, not an
    object, to reload)."""
    import uvicorn

    if not reload:
        uvicorn.run(app, factory=True, host=host, port=port, app_dir=str(ROOT))
        return
    # The worker is a new process and gets this one's environment as its start-up environment, which code run for a
    # student can read. Leave .env's values out: the worker loads the file itself.
    for name in envfile.added:
        os.environ.pop(name, None)
    # A reload waits for the old worker to stop. A chat turn's slow model call (or the memory agent behind it) once
    # kept the old worker serving for minutes, so new code never went live: give it 5 s, then stop it.
    uvicorn.run(app, factory=True, host=host, port=port, app_dir=str(ROOT), reload=True, timeout_graceful_shutdown=5,
                reload_dirs=[str(ROOT / d) for d in WATCH if (ROOT / d).is_dir()],
                reload_includes=["*.py", "*.yaml"],
                # test files and generated results do not change the running service
                reload_excludes=["*/tests/*", "*/test_results/*", "*/__pycache__/*"])
