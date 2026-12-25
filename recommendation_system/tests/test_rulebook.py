"""UG-rulebook verifier: DSL, compile/lint, plan model, checker outcomes, settings / waivers, the refine loop and
the service / gateway surface."""
from __future__ import annotations

import json

import pytest

from recommendation_system.src.models import SemesterCourse, TermPlan
from recommendation_system.src.rulebook import (NOT_EVALUATED, PASS, VIOLATED, WAIVED, RuleSettings, Waiver,
                                                check_plan, load_rulebook, validate_settings, validate_waivers)
from recommendation_system.src.rulebook.dsl import Evaluator, MissingData, ParseError, parse
from recommendation_system.src.rulebook.model import batch_of, prereq_groups, programme_of, sem_no_of
from recommendation_system.src.service import RecommendationService, RecServiceError

from .conftest import edit_json


# ---------------------------------------------------------------- DSL
class Tiny:
    def __init__(self, **names):
        self.names = names

    def lookup(self, n):
        if n not in self.names:
            raise MissingData(n)
        return self.names[n]

    def attr(self, o, a):
        return o[a]


def ev(src, **names):
    return Evaluator(Tiny(**names), src).ev(parse(src), {})


def test_dsl_precedence_and_aggregates():
    assert ev("1 + 2 * 3 == 7") is True
    assert ev("not false and true -> false") is False          # (not false and true) -> false
    assert ev("a -> b -> c", a=True, b=False, c=False) is True  # right-associative
    xs = [{"v": 3}, {"v": 5}, {"v": 9}]
    assert ev("sum(x in xs where x.v > 3: x.v)", xs=xs) == 14
    assert ev("count(x in xs: x.v >= 5)", xs=xs) == 2
    assert ev("forall x in xs: x.v > 2", xs=xs) and not ev("exists x in xs: x.v > 9", xs=xs)
    assert ev("k in {2, 3, 4}", k=3) and ev("m[\"BTech\"] == 12", m={"BTech": 12})
    assert ev("true * 5 + false") == 5  # booleans count as 0/1 in arithmetic
    with pytest.raises(ParseError):
        parse("forall x in : x")
    with pytest.raises(MissingData):
        ev("unknown_fact > 1")


def test_violations_return_counterexample_bindings():
    xs = [{"id": "A", "v": 1}, {"id": "B", "v": 7}]
    src = "flag -> forall x in xs: x.v < 5"
    e = Evaluator(Tiny(flag=True, xs=xs), src)
    out = e.violations(parse(src), {})
    assert [w["binding"]["x"]["id"] for w in out] == ["B"] and out[0]["failed"] == "x.v < 5"
    assert Evaluator(Tiny(flag=False, xs=xs), src).violations(parse(src), {}) == []  # premise false: vacuous


# ---------------------------------------------------------------- compile / lint
def test_rulebook_compiles_and_lints_clean():
    rb = load_rulebook()
    rep = rb.lint_report()
    assert rep["counts"] == {"COMPILED": 49, "UNFORMALIZED": 33, "DISABLED": 1} and rep["lint_errors"] == []
    assert rb.by_id("6.1.5-MAX-LOAD").hard and rb.parameters["max_credits"] == 65


def test_lint_rejects_unknown_names(tmp_path):
    from recommendation_system.src.rulebook.loader import DEFAULT_RULEBOOK
    d = json.loads(DEFAULT_RULEBOOK.read_text())
    d["rules"][0]["formula"] = "forall c in courses: c.colour == 1 and mystery_fact"
    p = tmp_path / "rules.json"
    p.write_text(json.dumps(d))
    r = load_rulebook(p).rules[0]
    assert r.status == "LINT_ERROR" and "mystery_fact" in r.reason and ".colour" in r.reason


# ---------------------------------------------------------------- plan model helpers
def test_semester_numbering_programme_and_prereq_groups():
    assert sem_no_of(2, "2027-EVEN") == 4 and sem_no_of(3, "2027-ODD") == 5
    assert batch_of(2, "2027-EVEN") == 2025 and batch_of(1, "2026-ODD") == 2026
    assert programme_of("BTECH_CHE") == ("BTech", "CHE") and programme_of("DD_EE")[0] == "DualDegree"
    assert prereq_groups({"AND": ["A", {"OR": ["B", "C"]}]}) == ["A", ["B", "C"]]


# ---------------------------------------------------------------- checker on real plans
def _plan(engine, now, sid="S1024"):
    plan, report = engine.build_plan(sid, now)
    return plan, report


def _move(sp, graph, code, term):
    for tp in sp.terms:
        tp.courses = [c for c in tp.courses if c.code != code]
    tp = next((t for t in sp.terms if t.term == term), None)
    if tp is None:
        tp = TermPlan(term=term, total_credits=0)
        sp.terms.append(tp)
    tp.courses.append(SemesterCourse(code=code, slot="x", stream="CORE", why="test",
                                     credits=graph.courses[code].credits))


def test_real_plan_passes_and_reports_coverage_honestly(engine, store, now):
    plan, report = _plan(engine, now)
    st = store.load_student("S1024")
    rep = check_plan(engine.graph, st.profile, plan.semester_plan, st.preferences)
    counts = rep.coverage()["counts"]
    assert rep.feasible and counts.get(VIOLATED, 0) == 0
    # the placeholder KB has no institute-core courses / templates: those rules are not judged, not "passed"
    ne = {r.rule_id: r.reason for r in rep.results if r.outcome == NOT_EVALUATED}
    assert "6.1.5-MIN-LOAD" in ne and "complete_registration" in ne["6.1.5-MIN-LOAD"]
    assert "8.2-TOTAL-CREDITS" in ne and "FAQ1-DEPT-AT-TEMPLATE" in ne
    assert {r.rule_id for r in rep.results if r.outcome == PASS} >= {"6.1.1-PREREQ", "7.1.3-OFFERED",
                                                                    "6.1-NO-CLASH", "6.1.5-MAX-LOAD"}
    assert report.rulebook["feasible"] and "ug_rulebook" in report.checks_run


def test_seeded_violations_are_caught_with_witnesses_citations_and_repairs(engine, store, now):
    plan, _ = _plan(engine, now)
    st = store.load_student("S1024")
    g = engine.graph
    sp = plan.semester_plan.model_copy(deep=True)
    _move(sp, g, "CHE411", "2027-ODD")    # needs CHE311 and CHE312 first; also slot A with CHE213
    _move(sp, g, "CHE313", "2028-EVEN")   # ODD-only course
    _move(sp, g, "CHE324", "2031-ODD")    # semester 13 > 12-semester maximum
    rep = check_plan(g, st.profile, sp, st.preferences)
    by = {r.rule_id: r for r in rep.results}
    assert not rep.feasible
    pre = by["6.1.1-PREREQ"]
    assert pre.outcome == VIOLATED and pre.source == "UG Manual (2017) §6.1.1"
    assert {w.binding["p"] for w in pre.witnesses} == {"CHE311", "CHE312"}
    assert pre.witnesses[0].message.startswith("CHE411 in S5 (2027-ODD) needs CHE31")
    assert pre.witnesses[0].repair.kind == "forbid" and pre.witnesses[0].repair.course == "CHE411"
    off = by["7.1.3-OFFERED"].witnesses[0]
    assert off.message.startswith("CHE313 is not offered in the even semester (2028-EVEN)") and off.term == "2028-EVEN"
    dur = by["8.1-MAX-DURATION"].witnesses[0]
    assert dur.measures["s.sem_no"] == 13 and dur.measures["max_duration[programme]"] == 12
    assert dur.repair.kind == "empty_term" and dur.repair.term == "2031-ODD"
    assert by["6.1-NO-CLASH"].outcome == VIOLATED


def test_max_load_uses_manual_units_and_cpi_overload(engine, store, now):
    plan, _ = _plan(engine, now)
    st = store.load_student("S1024")
    g = engine.graph
    sp = plan.semester_plan.model_copy(deep=True)
    tp = next(t for t in sp.terms if t.term == "2028-ODD")
    for code in ("HSS101", "HSS102", "CHE324"):  # +12 KB credits: well past 65 manual credits (x2.7)
        tp.courses.append(SemesterCourse(code=code, slot="x", stream="CORE", why="t", credits=4))
    rep = check_plan(g, st.profile, sp, st.preferences, only={"6.1.5-MAX-LOAD"})
    w = rep.results[0].witnesses[0]
    assert rep.results[0].outcome == VIOLATED and w.repair.kind == "cap" and w.repair.cap == 24
    load = w.measures["sum(c in courses: c.credits * at(c, s))"]
    assert load > 70 and f"{load} credits, above the 65-credit maximum" in w.message
    rich = st.profile.model_copy(update={"cpi": 9.1})  # CPI >= 8.5 lifts the limit to 70, still exceeded
    w2 = check_plan(g, rich, sp, st.preferences, only={"6.1.5-MAX-LOAD"}).results[0].witnesses[0]
    assert "above the 70-credit maximum" in w2.message and w2.repair.cap == 25


def test_missing_required_fact_is_not_evaluated(engine, store, now):
    plan, _ = _plan(engine, now)
    st = store.load_student("S1024")
    odd = st.profile.model_copy(update={"programme_id": "XYZ_CHE"})  # programme type unknown
    rep = check_plan(engine.graph, odd, plan.semester_plan, st.preferences, only={"8.1-MAX-DURATION"})
    assert rep.results[0].outcome == NOT_EVALUATED and "programme" in rep.results[0].reason


# ---------------------------------------------------------------- settings and waivers
def test_students_cannot_relax_hard_rules_and_waivers_need_sugc_authority():
    rb = load_rulebook()
    assert validate_settings(RuleSettings.model_validate({"rules": {"9.3-AVOID-PROBATION": {"weight": 10}}}), rb) == []
    errs = validate_settings(RuleSettings.model_validate({"rules": {"6.1.5-MAX-LOAD": {"weight": 0}}}), rb)
    assert errs and "SUGC waiver" in errs[0]
    ok = Waiver(rule_id="6.1.1-PREREQ", reference="SUGC/2027/14", granted_by="SUGC", date="2027-01-10")
    bad = Waiver(rule_id="8.1-MAX-DURATION", reference="x", granted_by="SUGC", date="2027-01-10")
    assert validate_waivers([ok], rb) == [] and "does not allow" in validate_waivers([bad], rb)[0]
    with pytest.raises(Exception):
        Waiver(rule_id="6.1.1-PREREQ", reference="", granted_by="SUGC", date="2027-01-10")


def test_scoped_waiver_lifts_only_its_course(engine, store, now):
    plan, _ = _plan(engine, now)
    st = store.load_student("S1024")
    g = engine.graph
    sp = plan.semester_plan.model_copy(deep=True)
    _move(sp, g, "CHE313", "2028-EVEN")
    _move(sp, g, "CHE322", "2029-EVEN")
    prof = st.profile.model_copy(update={"rule_waivers": [
        {"rule_id": "7.1.3-OFFERED", "reference": "SUGC/27/3", "granted_by": "SUGC", "date": "2027-03-01",
         "course": "CHE313"}]})
    r = check_plan(g, prof, sp, st.preferences, only={"7.1.3-OFFERED"}).results[0]
    assert r.outcome == VIOLATED and [w.binding["c"] for w in r.witnesses if not w.waived_by] == ["CHE322"]
    prof2 = prof.model_copy(update={"rule_waivers": prof.model_extra["rule_waivers"] + [
        {"rule_id": "7.1.3-OFFERED", "reference": "SUGC/27/4", "granted_by": "SUGC", "date": "2027-03-01",
         "course": "CHE322"}]})
    assert check_plan(g, prof2, sp, st.preferences, only={"7.1.3-OFFERED"}).results[0].outcome == WAIVED


# ---------------------------------------------------------------- refine loop (VeriPlan)
def test_refine_loop_turns_violations_into_nogoods_and_resolves(data_dir, now):
    from recommendation_system.src.pipeline import RecommendationEngine
    from recommendation_system.src.storage import JSONStore
    # a KB whose credits count 4x in manual units: every 19-credit term breaks the 65-credit maximum
    edit_json(data_dir / "kb" / "rules.json", lambda d: d["rulebook"].update(credit_unit_factor=4.0))
    eng = RecommendationEngine(JSONStore(data_dir))
    plan, report = eng.build_plan("S1024", now)
    v = plan.semester_plan.verification
    assert v["verified"] and report.ok and len(v["iterations"]) == 2
    first = v["iterations"][0]
    assert first["hard_violations"] == ["6.1.5-MAX-LOAD"]
    assert {r["kind"] for r in first["repairs"]} == {"cap"} and all(r["cap"] == 16 for r in first["repairs"])
    assert all(t.total_credits <= 16 for t in plan.semester_plan.terms)


def test_refine_loop_is_bounded(data_dir, now):
    from recommendation_system.src.pipeline import RecommendationEngine
    from recommendation_system.src.storage import JSONStore
    edit_json(data_dir / "kb" / "rules.json", lambda d: d["rulebook"].update(max_repair_iterations=1,
                                                                            credit_unit_factor=4.0))
    plan, report = RecommendationEngine(JSONStore(data_dir)).build_plan("S1024", now)
    v = plan.semester_plan.verification
    assert len(v["iterations"]) == 1 and v["iterations"][0]["stopped"] == "iteration budget reached"
    assert not report.ok and "UG_RULE_VIOLATION" in report.codes()
    issue = next(i for i in report.issues if i.code == "UG_RULE_VIOLATION")
    assert issue.ref == "6.1.5-MAX-LOAD" and issue.details["section"].startswith("6.1.5") and issue.details["repair"]["kind"] == "cap"


def test_disabled_rulebook_leaves_the_seven_checks(data_dir, now):
    from recommendation_system.src.pipeline import RecommendationEngine
    from recommendation_system.src.storage import JSONStore
    edit_json(data_dir / "kb" / "rules.json", lambda d: d["rulebook"].update(enabled=False))
    plan, report = RecommendationEngine(JSONStore(data_dir)).build_plan("S1024", now)
    assert report.ok and report.rulebook is None and plan.semester_plan.verification is None


# ---------------------------------------------------------------- service
@pytest.fixture
def svc(data_dir, now):
    # the fixture's private calendar copy: the shared sample files kept this test's study blocks between runs
    s = RecommendationService(str(data_dir), calendar_students_dir=str(data_dir / "calendar"))
    s.replan("S1024", "initial", now.isoformat())
    return s


def test_service_rulebook_surface(svc, now):
    rb = svc.get_rulebook(rule_id="6.1.5-MAX-LOAD")
    assert rb["rules"][0]["section"].startswith("6.1.5") and rb["kb_config"]["credit_unit_factor"] == 2.7
    assert svc.get_rulebook(status="UNFORMALIZED")["lint"]["counts"]["UNFORMALIZED"] == 33
    clean = svc.check_plan_rules("S1024")
    assert clean["feasible"] and all(r["outcome"] != "VIOLATED" for r in clean["results"])
    bad = svc.check_plan_rules("S1024", edits=[{"op": "move", "code": "CHE313", "term": "2028-EVEN"}])
    assert not bad["feasible"] and any(r["rule_id"] == "7.1.3-OFFERED" for r in bad["results"])
    with pytest.raises(RecServiceError):
        svc.check_plan_rules("S1024", edits=[{"op": "teleport", "code": "CHE313"}])


def test_service_rule_settings_and_waivers(svc, now):
    out = svc.set_rule_settings("S1024", {"9.3-AVOID-PROBATION": {"weight": 20}}, now.isoformat(), replan=False)
    assert out["rule_settings"]["rules"]["9.3-AVOID-PROBATION"]["weight"] == 20
    with pytest.raises(RecServiceError, match="SUGC"):
        svc.set_rule_settings("S1024", {"6.1.1-PREREQ": {"weight": 0}}, replan=False)
    w = svc.record_rule_waiver("S1024", {"rule_id": "6.1.1-PREREQ", "reference": "SUGC/27/9", "granted_by": "SUGC",
                                         "date": "2027-02-01", "course": "CHE411"}, now.isoformat(), replan=True)
    assert w["rule_waivers"][0]["reference"] == "SUGC/27/9" and w["replan"]["validation_ok"]
    with pytest.raises(RecServiceError, match="does not allow"):
        svc.record_rule_waiver("S1024", {"rule_id": "8.1-MAX-DURATION", "reference": "x", "granted_by": "SUGC",
                                         "date": "2027-02-01"}, replan=False)
