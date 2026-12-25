"""
Launcher for the Learning Buddy Calendar Object API & Visual Testing UI.
Run with:
    python "calander object/run_server.py"
Then open http://127.0.0.1:8000 in your browser.
"""

from __future__ import annotations

import sys
from pathlib import Path
import uvicorn

current_dir = Path(__file__).resolve().parent
if str(current_dir) not in sys.path:
    sys.path.insert(0, str(current_dir))

from src.api import create_app

app = create_app()

if __name__ == "__main__":
    print("Starting Calendar Object API & Visual Testing UI at http://127.0.0.1:8000 ...")
    uvicorn.run(app, host="127.0.0.1", port=8000)

