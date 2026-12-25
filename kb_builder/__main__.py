"""python -m kb_builder [--source DIR] [--out DIR] [--no-coverage]"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from .build import OUT, SOURCE, build


def main() -> None:
    ap = argparse.ArgumentParser(prog="kb_builder")
    ap.add_argument("--source", default=str(SOURCE))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--no-coverage", action="store_true", help="skip the independent text-scan coverage check")
    args = ap.parse_args()
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    res = build(Path(args.source), Path(args.out), coverage=not args.no_coverage)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
