"""Academic term helpers.

Term labels look like ``2027-EVEN`` / ``2027-ODD``.  The EVEN term of year Y
runs Jan-May Y and the ODD term runs Jul-Nov Y (December is the winter break, spent planning the EVEN term), so
chronologically
``2027-EVEN < 2027-ODD < 2028-EVEN``.  An academic year starts with ODD, so
programme year ``n`` = (ODD, EVEN).
"""
from __future__ import annotations

from datetime import date


def parse_term(term: str) -> tuple[int, str]:
    year, kind = term.split("-")
    kind = kind.upper()
    if kind not in ("ODD", "EVEN"):
        raise ValueError(f"bad term label {term!r}")
    return int(year), kind


def term_key(term: str) -> tuple[int, int]:
    year, kind = parse_term(term)
    return year, 0 if kind == "EVEN" else 1


def next_term(term: str) -> str:
    year, kind = parse_term(term)
    return f"{year}-ODD" if kind == "EVEN" else f"{year + 1}-EVEN"


def term_sequence(start: str, n: int) -> list[str]:
    out = [start]
    while len(out) < n:
        out.append(next_term(out[-1]))
    return out[:n]


def term_kind(term: str) -> str:
    return parse_term(term)[1]


def term_start_date(term: str) -> date:
    year, kind = parse_term(term)
    return date(year, 1, 1) if kind == "EVEN" else date(year, 7, 20)


def term_end_date(term: str) -> date:
    year, kind = parse_term(term)
    return date(year, 5, 31) if kind == "EVEN" else date(year, 11, 30)


def planning_profile(profile, today: date):
    """The profile to plan from on ``today``. Once a term has ended (the break after it: December after ODD, the
    summer after EVEN) it is over: its registered courses count as taken and planning starts at the next term, so a
    2026-ODD student planned on 10 Dec gets a plan from 2027-EVEN. The stored profile is not changed (its courses are
    kept, as registered, until the grades come); a profile still inside its term is returned as it is."""
    from .models import CompletedCourse
    p = profile
    for _ in range(2):  # at most a term and its break behind
        if today <= term_end_date(p.current_term):
            break
        done = p.completed_codes
        _, kind = parse_term(p.current_term)
        p = p.model_copy(update={
            "completed_courses": list(p.completed_courses) + [CompletedCourse(code=c, term=p.current_term)
                                                              for c in p.current_courses if c not in done],
            "current_courses": [],
            "current_term": next_term(p.current_term),
            "current_year": p.current_year + (1 if kind == "EVEN" else 0),  # programme year n = (ODD, EVEN)
            "terms_remaining": max(1, p.terms_remaining - 1) if p.terms_remaining else p.terms_remaining,
        })
    return p


def terms_remaining(current_year: int, current_term: str, duration_terms: int) -> int:
    """Terms left including the current one."""
    elapsed = (current_year - 1) * 2 + (1 if term_kind(current_term) == "EVEN" else 0)
    return max(1, duration_terms - elapsed)
