"""A newly onboarded student gets a plan (demo account S5099, 2026-12-09).

The student finished onboarding with no goal, so no plan could be made; the first plan then came from a goal
switch. Four things kept it from ever being saved, each tested here:
  * only event "initial" could save a first plan, and the switch replans with goal.changed;
  * the first plan kept the running term only, so a saved plan never showed the later terms;
  * GOAL_PRIMARY sat above GRADUATION in the priority stack, so the solver filled terms with goal electives
    before the programme's compulsory courses (CHE201, CHE453 never placed, 8.2-COMPULSORY failed);
  * every option of a SCHEME choice (ELC111 / ELC112 / ELC113) counted as compulsory;
and the plan held PhD / graduate-seminar and 0-credit courses (ENG799, CHE801, CS801).
"""
from types import SimpleNamespace

from recommendation_system.src.models import (Course, Programme, Slot, StreamWeight, Structure,
                                              close_filled_fixed_slots, is_compulsory_for)
from recommendation_system.src.replan import ReplanOrchestrator
from recommendation_system.src.semester_solver import solver_pool
from recommendation_system.src.validator import UG_RULE_VIOLATION, ValidationIssue

SID = "S1024"


def _fail_only_deferred_rules(orch: ReplanOrchestrator, monkeypatch) -> None:
    """Every multi-term plan fails a whole-degree rule that a first plan may defer (8.2-COMPULSORY)."""
    real = orch.engine.validate

    def validate(plan, st, gap_set, now):
        report = real(plan, st, gap_set, now)
        if len(plan.semester_plan.terms) > 1:
            report.issues.append(ValidationIssue(UG_RULE_VIOLATION, "CHE201 is not placed", ref="8.2-COMPULSORY",
                                                 details={"rule_id": "8.2-COMPULSORY", "hard": True}))
        return report

    monkeypatch.setattr(orch.engine, "validate", validate)


def test_a_student_with_no_plan_gets_a_first_plan_from_a_goal_change(store, now, monkeypatch):
    orch = ReplanOrchestrator(store)
    _fail_only_deferred_rules(orch, monkeypatch)
    res = orch.handle(SID, "goal.changed", now)
    assert res.committed, [i.message for i in res.validation.issues]
    assert res.plan.scope == "first" and "8.2-COMPULSORY" in res.plan.deferred_rules
    # every term the solver placed is kept, not only the running one
    assert len(res.plan.semester_plan.terms) > 1
    assert any(w.ref == "8.2-COMPULSORY" for w in res.validation.warnings)  # the shortfall is still reported
    assert store.load_student(SID).plans.current().scope == "first"


def test_a_full_plan_is_not_replaced_by_one_that_fails_a_degree_rule(store, now, monkeypatch):
    orch = ReplanOrchestrator(store)
    assert orch.handle(SID, "initial", now).committed  # a full plan that passes every rule
    _fail_only_deferred_rules(orch, monkeypatch)
    res = orch.handle(SID, "goal.changed", now)
    assert not res.committed
    assert store.load_student(SID).plans.current_plan_version == 1


def test_degree_requirements_are_solved_before_the_goal(engine, store, now):
    st = store.load_student(SID)
    stack = [s for s in st.goals.priority_stack if s.stream != "GOAL_PRIMARY"]
    st.goals.priority_stack = [StreamWeight(stream="GOAL_PRIMARY", weight=1.0), *stack]  # as a goal switch leaves it
    assert st.goals.stream_order()[0] == "GOAL_PRIMARY"
    gap = engine.stage_gap(st, now)
    scored = engine.stage_score(st, gap, engine.stage_candidates(st, gap, now), now)
    res = engine.semester_solver.solve(st.profile, st.goals, scored, gap_set=gap)
    order = [k for k in res.stage_values if not k.startswith("early:")]
    assert "GRADUATION" in order and "GOAL_PRIMARY" in order
    assert order.index("GRADUATION") < order.index("GOAL_PRIMARY")


def _course(code: str, credits: int, typ: str, **extra) -> Course:
    return Course(code=code, title=code, dept=code[:3], credits=credits, type=typ, **extra)


def test_a_scheme_option_is_not_compulsory():
    """ELC111 / ELC112 / ELC113 all carry the SCHEME template semester for a 9-credit slot: each is one option."""
    che = Programme(id="BTECH_CHE", name="ChE", total_credits_required=100, slots=[Slot(id="sc", type="SCHEME", credits=9)])
    tpl = {"template_semesters": {"BTECH_CHE": 1}, "slot_for": {"BTECH_CHE": "SCHEME"}}
    courses = [_course(code, 9, "SCHEME", **tpl) for code in ("ELC111", "ELC112", "ELC113")]
    courses.append(_course("CHE201", 3, "DC", slot_for={"BTECH_CHE": "DC"}, template_semesters={"BTECH_CHE": 3}))
    close_filled_fixed_slots(Structure(programme=che, programmes=[che], courses=courses))
    for c in courses[:3]:
        assert not is_compulsory_for(c, "BTECH_CHE"), c.code
    assert is_compulsory_for(courses[3], "BTECH_CHE")


def test_the_solver_pool_leaves_out_graduate_and_zero_credit_courses():
    courses = {c.code: c for c in [
        _course("CHE201", 3, "DC", slot_for={"BTECH_CHE": "DC"}, template_semesters={"BTECH_CHE": 3}),
        _course("CS350", 9, "DE", slot_for={}, template_semesters={}),
        _course("ENG799", 0, "HSS"), _course("CHE801", 0, "DE"), _course("CS731", 9, "DE"),
        _course("CS801", 9, "DE"),
    ]}
    graph = SimpleNamespace(courses=courses,
                            programme_for=lambda pid: SimpleNamespace(slots=[SimpleNamespace(type="DC")]))
    profile = SimpleNamespace(remaining_slot_credits={"DC": 3})
    wanted = {"CS350", "ENG799", "CHE801", "CS731", "CS801"}  # goal candidates
    pool = solver_pool(graph, profile, "BTECH_CHE", wanted)
    assert {"CHE201", "CS350"} <= pool
    assert not pool & {"ENG799", "CHE801", "CS731", "CS801"}
    # a course the student took, registered for or pinned stays whatever its level
    assert "CS731" in solver_pool(graph, profile, "BTECH_CHE", wanted, protected=frozenset({"CS731"}))
