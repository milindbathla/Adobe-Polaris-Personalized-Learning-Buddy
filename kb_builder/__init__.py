"""KB builder: data/Courses of Study/ (institute PDFs) -> data/kb/ (JSON partitions + quality report).

    python -m kb_builder            # build (re-runnable as new PDFs arrive)
    python -m kb_builder --no-coverage

Modules: common (codes, credits, topics), catalogue (Courses of Study), schedule (offerings),
academic_calendar (DOAA calendar), senate (change log), build (orchestrates, cross-checks, report).
"""
__version__ = "1.0.0"
