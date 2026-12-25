"""A student's own add or drop for the running term: what the UG rules do not allow, checked course by course.

The planner silently leaves out a registered course it cannot place, so validating its plan alone cannot refuse one.
Courses already registered are facts and are not checked again (S1024: registered in a term its listing omits).
Class-time clashes are checked by the caller, which holds the published meeting times."""
from __future__ import annotations

from typing import Any

from .graph import normalize_expr
from .models import Profile, earliest_semester_for, is_compulsory_for, template_semester_for
from .rulebook.model import sem_no_of
from .terms import parse_term


def _needs(expr: Any) -> str:
    """A prerequisite tree in words: "ESO207 and (CS201 or CS202)"."""
    if isinstance(expr, str):
        return expr
    op, children = expr
    parts = [_needs(c) if isinstance(c, str) else f"({_needs(c)})" for c in children]
    return f" {op.lower()} ".join(parts)


def check_registration(graph, params: dict[str, Any], profile: Profile, proposed: list[str],
                       before: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """``profile`` is the student before the change, ``proposed`` the registrations asked for, ``before`` the
    courses the student had in front of them (the registrations, or the plan's courses for this term while there
    are none). ``params`` are the rulebook's parameters. Returns (problems {rule, courses, message}, warnings)."""
    pid, term = profile.programme_id, profile.current_term
    kind = parse_term(term)[1]
    sem = sem_no_of(profile.current_year, term)
    done = profile.completed_codes
    new = [c for c in proposed if c not in set(profile.current_courses)]
    problems: list[dict[str, Any]] = []

    def refuse(rule: str, courses: list[str], message: str) -> None:
        problems.append({"rule": rule, "courses": courses, "message": message})

    for code in new:
        course = graph.courses[code]
        if code in done:
            refuse("ALREADY_PASSED", [code], f"You have already passed {code}.")
            continue
        same = sorted(a for a in course.anti_req if a in done or a in proposed)
        if same:
            refuse("5.1-OE-SAME-TOPIC", [code], f"{code} covers the same topic as {', '.join(same)}.")
        if kind not in course.offered_in:
            refuse("NOT_OFFERED", [code], f"{code} is not offered in the {kind.lower()} semester.")
        if not graph.prereqs_satisfied(code, done):
            refuse("6.1.1-PREREQ", [code], f"{code} needs {_needs(normalize_expr(course.prereq_expr))} first.")
        earliest = earliest_semester_for(course, pid)
        if earliest and sem < earliest and code not in profile.backlog_codes:
            refuse("EARLIEST_SEMESTER", [code],
                   f"{code} opens from semester {earliest}; you are in semester {sem}.")

    def credits(codes) -> int:
        return sum(graph.courses[c].credits for c in codes if c in graph.courses)

    total, had = credits(proposed), credits(before)
    cap = profile.credit_cap_overrides.get(term) or (
        params["overload_max_credits"] if (profile.cpi or 0) >= params["overload_cpi"] else params["max_credits"])
    if new and total > cap:
        refuse("6.1.5-MAX-LOAD", new, f"That is {total} credits; the limit for this semester is {cap}.")
    on_probation = f"S{sem}" in ((profile.model_extra or {}).get("rule_facts") or {}).get("probation_semesters", [])
    floor = params["probation_min_credits" if on_probation else "min_credits"]
    dropped = [c for c in before if c not in proposed]
    # only a drop can be refused for this: a load that is already short may still be added to
    if dropped and total < floor and total < had and sem < graph.programme_for(pid).duration_terms:
        refuse("6.1.5-MIN-LOAD", dropped, f"That leaves {total} credits; you must keep at least {floor}.")

    warnings = [f"{c} is compulsory: you will have to take it in a later semester." for c in dropped
                if c in graph.courses and is_compulsory_for(graph.courses[c], pid)]
    # 6.1.1-CORE-AT-TEMPLATE (a soft rule): a core course outside its template semester needs the instructor
    for code in new:
        course = graph.courses[code]
        due = template_semester_for(course, pid)
        if due and due != sem and is_compulsory_for(course, pid) and code not in done:
            warnings.append(f"{code} is a semester {due} core course: the instructor has to accept you.")
    return problems, warnings
