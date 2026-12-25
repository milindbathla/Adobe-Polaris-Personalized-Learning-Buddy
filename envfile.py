"""The repository's one .env, loaded into os.environ (imported by backend.app.db.database, assessment_agent.config,
flashcards and voice_learn).

A variable that is already set in the environment wins, even when it is set to an empty string, so a process (a
test, a simulation, a container) can always override the file. Parsing is stdlib only: ``KEY=VALUE`` lines,
optional ``export`` prefix, ``#`` comments, single or double quotes around the value. Values are never logged.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent
# LiteLLM downloads its price list on import unless this is set; set here so no service makes that outbound call.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
# Outside PRODUCTION mode LiteLLM reads any .env it finds into the process by itself; this module decides what is loaded.
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")
_loaded: set[Path] = set()
added: set[str] = set()  # names .env put into os.environ (devserver removes them before starting its reload worker)


def _parse(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if not key:
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        elif " #" in val:  # an inline comment after an unquoted value
            val = val.split(" #", 1)[0].rstrip()
        out[key] = val
    return out


def load(path: Optional[str | Path] = None) -> dict[str, str]:
    """Load ``path`` (default: the repository root's .env) once per process. Returns the variables it set."""
    p = Path(path) if path else ROOT / ".env"
    if p in _loaded or not p.is_file():
        return {}
    _loaded.add(p)
    new: dict[str, str] = {}
    for k, v in _parse(p.read_text(encoding="utf-8")).items():
        if k not in os.environ:
            os.environ[k] = v
            new[k] = v
    # OLLAMA_API_BASE is read as an alias of the shared EMBEDDING_API_BASE (backend/app/ingest/careers.py)
    if not os.environ.get("EMBEDDING_API_BASE") and os.environ.get("OLLAMA_API_BASE"):
        os.environ["EMBEDDING_API_BASE"] = os.environ["OLLAMA_API_BASE"]
    added.update(new)
    return new
