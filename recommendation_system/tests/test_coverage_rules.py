"""Goal-coverage rules found by the onboarding tests (2026-11-30).

* A course that teaches a skill blocks self-study only if it can still finish before the goal's target: MTH302
  (EVEN, after MTH102) cannot end by 15 Feb 2028, so a data-science goal never got a first plan.
* A skill nothing in the KB teaches yet is a data gap, a warning while the data is incomplete (CLAUDE.md 9.1),
  not an error that blocks the whole first plan (workbook goals with nc_* skills)."""
from __future__ import annotations

from datetime import date

from recommendation_system.src.models import Plan, SemesterPlan, TermPlan, WeeklyPlan
from recommendation_system.src.validator import GOAL_COVERAGE_ERROR, GOAL_SKILL_NO_DATA, PlanValidator


def _plan(now, first_term="2027-EVEN"):
    return Plan(plan_version=1, created_at=now, trigger="TEST",
                semester_plan=SemesterPlan(terms=[TermPlan(term=first_term, total_credits=0, courses=[])]),
                weekly_plan=WeeklyPlan(week="2027-W07", items=[]))


def _even_only_skill_with_resources(g):
    for sk in g.skills:
        teach = [c for c in g.courses if sk in g.course_skills(c)]
        res = [r for r in list(g.resources) + list(g.practice) if sk in g.item_skills(r)]
        if teach and res and all(set(g.courses[c].offered_in) == {"EVEN"} for c in teach):
            return sk
    return None


def test_a_course_that_cannot_finish_before_the_target_does_not_block_self_study(engine, now):
    v = engine.validator
    sk = _even_only_skill_with_resources(v.graph)
    if sk is None:
        import pytest
        pytest.skip("no skill taught only in even terms in this KB")
    # running term 2027-EVEN; the next even term ends after the target, so only self-study can make it
    assert v._has_path(_plan(now), sk, date(2027, 12, 31))
    # with time for the next even term, the course is the path the plan must take
    assert not v._has_path(_plan(now), sk, date(2029, 6, 30))


def test_a_skill_nothing_teaches_is_a_warning_not_a_blocking_error(engine, student, now, monkeypatch):
    monkeypatch.setattr(PlanValidator, "_has_path", lambda self, *a, **k: False)
    monkeypatch.setattr(PlanValidator, "_has_material", lambda self, sk: False)
    r = engine.validator.validate(_plan(now), student.profile, student.goals, student.mastery,
                                  calendar_event_ids=set())
    assert GOAL_COVERAGE_ERROR not in r.codes()
    assert any(w.code == GOAL_SKILL_NO_DATA for w in r.warnings)
    monkeypatch.setattr(PlanValidator, "_has_material", lambda self, sk: True)  # material exists: a real gap
    r = engine.validator.validate(_plan(now), student.profile, student.goals, student.mastery,
                                  calendar_event_ids=set())
    assert GOAL_COVERAGE_ERROR in r.codes()
