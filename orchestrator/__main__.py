"""python -m orchestrator [--port 8200] [--no-reload]   serve the API (reloads itself on code/config changes)
chat moved to chat_agent (python -m chat_agent, D122)"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    ap = argparse.ArgumentParser(prog="orchestrator")
    ap.add_argument("cmd", nargs="?", default="serve", choices=["serve"])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8200)
    ap.add_argument("--no-reload", action="store_true", help="do not restart when code or config changes")
    a = ap.parse_args()
    # reloads by itself when engine code or config/thresholds.yaml changes (devserver.py)
    from devserver import serve
    serve("orchestrator.api.app:create_app", a.host, a.port, reload=not a.no_reload)


if __name__ == "__main__":
    main()
