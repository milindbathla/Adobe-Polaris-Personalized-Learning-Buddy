"""Agent Gateway: the assessment agent and the recommendation system as APIs for orchestrating agents.

    registry.py   tool registry, argument checks, error envelope, audit log
    tools.py      assessment.* / recommendation.* / bridge.* tool definitions
    bridge.py     assessment evidence -> recommendation mastery (skill + course mapping)
    app.py        FastAPI app: REST resources + /api/agent/tools + /api/agent/execute
    __main__.py   python -m agent_gateway  (uvicorn server)
"""
from .app import build_registry, create_app

__all__ = ["build_registry", "create_app"]
