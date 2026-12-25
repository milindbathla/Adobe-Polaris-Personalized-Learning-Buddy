"""python -m agent_gateway [--host 127.0.0.1] [--port 8100] [--no-reload]

Reloads by itself when engine code or config/thresholds.yaml changes (devserver.py); --no-reload turns that off.

Environment: LLM_MODELS / LLM_API_KEYS (+ LLM_VALIDATOR_MODELS) for generation and judging,
AGENT_API_KEY to require a key, AGENT_AUDIT_LOG for the call log, ASSESSMENT_DATA_DIR and
RECOMMENDATION_DATA_DIR for the JSON stores, ASSESS_ENABLE_CODE_EXEC=1 to grade code server-side.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    ap = argparse.ArgumentParser(prog="agent_gateway")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8100)
    ap.add_argument("--no-reload", action="store_true", help="do not restart when code or config changes")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from devserver import serve
    serve("agent_gateway.app:create_app", args.host, args.port, reload=not args.no_reload)


if __name__ == "__main__":
    main()
