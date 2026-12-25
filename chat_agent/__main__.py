"""python -m chat_agent [--host 127.0.0.1] [--port 8250]"""
from __future__ import annotations

import argparse
import logging


def main() -> None:
    ap = argparse.ArgumentParser(prog="chat_agent")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8250)
    a = ap.parse_args()
    try:  # the repository's .env loader keeps variables already set in the shell (CLAUDE.md 4)
        import envfile
        envfile.load()
    except Exception:  # noqa: BLE001  inside Docker the variables come from compose's env_file
        pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    import uvicorn

    # the health check and the website's progress polling fire every second or so and bury the turn's own lines
    class _Quiet(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            m = record.getMessage()
            return "/api/health" not in m and "/progress" not in m

    logging.getLogger("uvicorn.access").addFilter(_Quiet())
    logging.getLogger("LiteLLM").setLevel(logging.WARNING)  # its "Completed Call" lines repeat what trace logs

    from .server import create_app

    uvicorn.run(create_app(), host=a.host, port=a.port)


if __name__ == "__main__":
    main()
