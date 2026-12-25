#!/usr/bin/env python3
"""
Flashcards CLI Runner (Backwards-compatible wrapper).

Usage:
    python run.py notes.pdf -o flashcards.json
    python run.py ui
    python run.py ui --framework streamlit
"""

import sys
from flashcards.cli import main

if __name__ == "__main__":
    sys.exit(main())
