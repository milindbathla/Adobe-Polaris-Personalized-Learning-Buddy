"""
Launcher for the Learning Buddy Recommendation System (counterpart of
``calander object/run_server.py``).

Run with:
    python recommendation_system/run_recommender.py S1024 --now 2027-02-15T08:00:00+05:30 --dry-run
Same flags as ``python -m recommendation_system`` (--event, --now, --data, --dry-run).
"""
from __future__ import annotations

import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from recommendation_system.__main__ import main  # noqa: E402

if __name__ == "__main__":
    main()
