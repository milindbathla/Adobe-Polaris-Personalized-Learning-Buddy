"""Phase 3b/4a: CP-SAT semester solver and 7-point validator (VT-01..VT-04)."""
from datetime import timedelta

from recommendation_system.src.graph import JSONGraphLoader
from recommendation_system.src.models import (
    Plan,
    ReasonTrace,
    SemesterCourse,
    SemesterPlan,
    TermPlan,
    WeeklyItem,
    WeeklyPlan,
)
from recommendation_system.src.semester_solver import SemesterSolver
from recommendation_system.src.terms import next_term, term_kind, term_sequence
from recommendation_system.src.validator import (
    EXISTENCE_ERROR,
    GOAL_COVERAGE_ERROR,
    REDUNDANCY_ERROR,
    RULE_ERROR,
    STUDY_ORDER_ERROR,
    TIME_REALISM_ERROR,
    TRACEABILITY_ERROR,
    ValidationReport,
)


def _solve(engine, st, now, **kw):
    gap = engine.stage_gap(st)
    scored = engine.stage_score(st, gap, engine.stage_candidates(st, gap, now), now)
    return engine.semester_solver.solve(st.profile, st.goals, scored, gap_set=gap, **kw)


def test_term_helpers():
    assert next_term("2027-EVEN") == "2027-ODD"
    assert next_term("2027-ODD") == "2028-EVEN"
    assert term_sequence("2027-EVEN", 3) == ["2027-EVEN", "2027-ODD", "2028-EVEN"]


def test_semester_solver_credit_caps(engine, student, now):
    """VT-01: 5 terms, <= 24 credits each, prerequisites strictly earlier."""
    student.profile.current_courses = []  # let the solver place everything freely
    res = _solve(engine, student, now)
    assert res.feasible
    plan = res.plan
    assert len(plan.terms) == 5
    g = engine.graph
    done = set(student.profile.completed_codes)
    for tp in plan.terms:
        assert tp.total_credits <= 24
        codes = {c.code for c in tp.courses}
        for code in codes:
            assert g.prereqs_satisfied(code, done), f"{code} in {tp.term}"
            assert term_kind(tp.term) in g.courses[code].offered_in
        done |= codes
    assert plan.unmet_slot_credits == {}
    scheduled = [c.code for tp in plan.terms for c in tp.courses]
    assert len(scheduled) == len(set(scheduled))


def test_backlog_immediate_registration(engine, student, now):
    """VT-02: failed CHE213 (ODD only) goes into the very next ODD term."""
    res = _solve(engine, student, now)
    terms = {c.code: tp.term for tp in res.plan.terms for c in tp.courses}
    first_odd = next(tp.term for tp in res.plan.terms if term_kind(tp.term) == "ODD")
    assert terms["CHE213"] == first_odd == "2027-ODD"
    che213 = next(c for tp in res.plan.terms for c in tp.courses if c.code == "CHE213")
    assert che213.stream == "BACKLOG" and "BACKLOG_REREG" in che213.reason_trace.rule_ids


def test_solver_locks_current_term_and_is_deterministic(engine, student, now):
    a = _solve(engine, student, now).plan
    b = _solve(engine, student, now).plan
    assert a.model_dump() == b.model_dump()
    assert {c.code for c in a.terms[0].courses} == {"CHE211", "CHE212"}


def test_solver_open_course_cap_and_goal_deadline(engine, student, now):
    plan = _solve(engine, student, now).plan
    for tp in plan.terms:
        per_stream = {}
        for o in tp.open_courses:
            per_stream[o.stream] = per_stream.get(o.stream, 0) + 1
        assert all(v <= 1 for v in per_stream.values())
    # SDE goal (deadline 2027-08-01) gets the NPTEL DSA course before the deadline
    first = {o.resource_id for o in plan.terms[0].open_courses}
    assert "res_nptel_dsa" in first


def test_solver_respects_anti_requisites_and_rejections(engine, student, now, store):
    kb = store.load_kb()
    for c in kb.structure.courses:
        if c.code == "CS201":
            c.anti_req = ["CS203"]
    engine.graph = JSONGraphLoader().load(kb)
    engine.semester_solver = SemesterSolver(engine.graph)
    plan = _solve(engine, student, now, rejected=frozenset({"CHE322"})).plan
    codes = {c.code for tp in plan.terms for c in tp.courses}
    assert not {"CS201", "CS203"} <= codes
    assert "CHE322" not in codes


# --------------------------------------------------------------------------
# validator
# --------------------------------------------------------------------------
def _item(rec, ref, minutes, week, at, kind="practice", stream="GOAL_PRIMARY", active=True, **trace):
    t = ReasonTrace(goal_id="g_sde_prep", gap_skill="sk_dsa", rule_ids=[])
    for k, v in trace.items():
        setattr(t, k, v)
    return WeeklyItem(rec_id=rec, kind=kind, ref_id=ref, stream=stream, week=week, scheduled_time=at,
                      minutes=minutes, active=active, reason_trace=t)


def _plan(now, terms=None, items=None):
    return Plan(plan_version=1, created_at=now, trigger="TEST",
                semester_plan=SemesterPlan(terms=terms or []),
                weekly_plan=WeeklyPlan(week="2027-W07", items=items or []))


def _validate(engine, st, plan, free=None):
    return engine.validator.validate(plan, st.profile, st.goals, st.mastery,
                                     free_minutes_by_week=free, calendar_event_ids=set())


def test_validator_accepts_real_plan(engine, store, now):
    plan, report = engine.build_plan("S1024", now)
    assert report.ok, [(i.code, i.message) for i in report.issues]
    assert len(report.checks_run) == 8 and report.checks_run[-1] == "ug_rulebook"
    assert report.rulebook["feasible"] and plan.semester_plan.verification["verified"]


def test_validator_catches_invalid_id(engine, student, now):
    """VT-03: fake course code CHE999 -> EXISTENCE_ERROR."""
    plan = _plan(now, terms=[TermPlan(term="2027-EVEN", total_credits=4, courses=[
        SemesterCourse(code="CHE999", slot="DC", stream="GRADUATION", why="x", credits=4)])])
    report = _validate(engine, student, plan)
    assert EXISTENCE_ERROR in report.codes()


def test_validator_time_overrun(engine, student, now):
    """VT-04: 600 min scheduled vs 400 free -> TIME_REALISM_ERROR."""
    items = [_item(f"r{i}", "itm_binary_tree_bfs", 60, "2027-W07", now + timedelta(hours=i)) for i in range(10)]
    report = _validate(engine, student, _plan(now, items=items), free={"2027-W07": 400})
    assert TIME_REALISM_ERROR in report.codes()
    ok = _validate(engine, student, _plan(now, items=items), free={"2027-W07": 600})
    assert TIME_REALISM_ERROR not in ok.codes()


def test_validator_time_ignores_blocks_already_past(engine, student, now):
    """Free time is counted from now on, so blocks earlier in the week are not held against it (S5098: "Plan my
    courses" on a Thursday was refused with "480 min scheduled > 414 free min")."""
    items = [_item(f"r{i}", "itm_binary_tree_bfs", 60, "2027-W07", now + timedelta(hours=i - 5)) for i in range(10)]
    plan = _plan(now, items=items)
    later, tight, no_now = ValidationReport(), ValidationReport(), ValidationReport()
    engine.validator._time(plan, {"2027-W07": 300}, later, now)
    assert TIME_REALISM_ERROR not in later.codes()  # 5 past blocks skipped, 300 min ahead fits 300 free
    engine.validator._time(plan, {"2027-W07": 299}, tight, now)
    assert TIME_REALISM_ERROR in tight.codes()
    engine.validator._time(plan, {"2027-W07": 300}, no_now)  # without a "now" every block counts, as before
    assert TIME_REALISM_ERROR in no_now.codes()


def test_validator_rule_errors(engine, student, now):
    heavy = [SemesterCourse(code=c, slot="DE", stream="GRADUATION", why="x", credits=4)
             for c in ("CHE321", "CHE323", "CHE326", "CHE211", "CHE212", "CHE311", "CHE314")]
    plan = _plan(now, terms=[TermPlan(term="2027-EVEN", total_credits=28, courses=heavy)])
    msgs = [i.message for i in _validate(engine, student, plan).issues if i.code == RULE_ERROR]
    assert any("exceeds cap" in m for m in msgs)
    assert any("CHE311 prerequisites" in m for m in msgs)  # needs CHE213 earlier
    odd = _plan(now, terms=[TermPlan(term="2027-EVEN", total_credits=4, courses=[
        SemesterCourse(code="CHE213", slot="DC", stream="BACKLOG", why="x", credits=4)])])
    assert any("not offered" in i.message for i in _validate(engine, student, odd).issues)


def test_validator_redundancy_study_order_trace(engine, student, now):
    items = [
        _item("r1", "itm_array_drills", 30, "2027-W07", now),  # evaluates sk_dsa (set mastered below)
        _item("r3", "itm_binary_tree_bfs", 30, "2027-W07", now + timedelta(hours=3), goal_id=None),
        # binary trees need arrays first: studying them the other way round is refused
        _item("r4", "t_binary_trees", 60, "2027-W07", now + timedelta(hours=4), kind="study"),
        _item("r5", "t_arrays", 60, "2027-W07", now + timedelta(hours=6), kind="study"),
    ]
    items[2].topic_ids, items[3].topic_ids = ["t_binary_trees"], ["t_arrays"]
    student.mastery.skills["sk_dsa"].p_mastery = 0.9
    report = _validate(engine, student, _plan(now, items=items))
    codes = report.codes()
    assert REDUNDANCY_ERROR in codes
    assert STUDY_ORDER_ERROR in codes
    assert TRACEABILITY_ERROR in codes


def test_validator_goal_coverage(engine, student, now):
    report = _validate(engine, student, _plan(now))  # empty plan cannot reach SDE skills
    assert GOAL_COVERAGE_ERROR in report.codes()
