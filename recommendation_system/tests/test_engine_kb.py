"""The template-correct ChE engine KB (kb_builder/engine_kb.py) and the solver's template stage."""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
KB = ROOT / "data" / "kb" / "engine" / "che_bt"
NOW = "2026-08-03T09:00:00+05:30"


@pytest.fixture
def first_year(tmp_path):
    """S2003 (survey R9003, first-year ChE, no goal) on the template KB, registered for semester 1."""
    sys.path.insert(0, str(ROOT / "data" / "student_state"))
    import seed_to_engines as S

    from recommendation_system.src.service import RecommendationService

    old = S.REC_KB
    S.REC_KB = KB / "kb"
    try:
        structure = json.loads((KB / "kb" / "structure.json").read_text())
        sem1 = [c["code"] for c in structure["courses"] if c.get("template_semester") == 1]
        st = S.build(json.loads((S.SEEDS / "S2003.json").read_text()), datetime.fromisoformat(NOW),
                     {"current_courses": sem1})
    finally:
        S.REC_KB = old
    prof = st["recommendation"]["profile.json"]
    prof["remaining_slot_credits"] = {s["type"]: s["credits"] for s in structure["programme"]["slots"]}
    prof["terms_remaining"] = 8
    shutil.copytree(KB / "kb", tmp_path / "kb")
    S.write(st, tmp_path / "students", tmp_path / "cal", "S2003")
    # the calendar the seed wrote, not the shared sample calendar files (a run used to leave S2003 events there)
    svc = RecommendationService(str(tmp_path), calendar_students_dir=str(tmp_path / "cal"))
    svc._need = lambda sid, *needs: svc._student(sid)  # these tests plan an undecided student on purpose
    return svc, structure


def test_the_kb_matches_the_programme_credit_table():
    """CHE:BT credit table: IC 112, E/SO 22, DC 125-128, DE 27, OE 54, scheme 54-58, total 394-401."""
    p = json.loads((KB / "kb" / "structure.json").read_text())["programme"]
    slots = {s["type"]: s["credits"] for s in p["slots"]}
    assert slots["IC"] == 112 and slots["ESO"] == 22 and slots["DE"] == 27 and slots["OE"] == 54
    assert 125 <= slots["DC"] + slots["DC_ALT"] <= 128
    assert 54 <= slots["SCHEME"] + slots["HSS"] <= 58
    assert 394 <= p["total_credits_required"] <= 401


def test_a_first_year_plan_follows_the_template_and_passes_every_rule(first_year):
    svc, structure = first_year
    r = svc.replan("S2003", "initial", now=NOW)
    tpl = {c["code"]: c["template_semester"] for c in structure["courses"] if c.get("template_semester")}
    terms = r["plan"]["semester_plan"]["terms"]
    assert len(terms) == 8
    for i, tp in enumerate(terms, start=1):
        for c in tp["courses"]:
            if c["code"] in tpl:
                assert tpl[c["code"]] == i, f"{c['code']} in S{i}, template S{tpl[c['code']]}"
        if i < 5:  # electives only from semester 5 (template note)
            assert not [c for c in tp["courses"] if c["slot"] in ("DE", "OE")]
    assert r["rulebook"]["coverage"]["counts"] == {"PASS": 49}  # nothing NOT_EVALUATED on this KB
    assert not r["plan"]["semester_plan"].get("unmet_slot_credits")


def test_completing_a_term_does_not_reshuffle_tied_electives(first_year):
    """The tie-break ranked courses by their position among the solve's variables, so completing courses
    shifted every rank and tied HSS electives swapped terms on each replan."""
    svc, _ = first_year
    a = svc.replan("S2003", "initial", now=NOW)["plan"]["semester_plan"]["terms"]
    cur = svc.store.load_student("S2003").profile.current_courses
    svc.update_record("S2003", completed=[{"code": c, "grade": "B", "term": "2026-ODD"} for c in cur],
                      current_courses=[c["code"] for c in a[1]["courses"]], close_term=True,
                      now="2026-11-20T10:00:00+05:30", replan=False)
    b = svc.replan("S2003", "profile.changed", now="2026-11-20T10:00:00+05:30")["plan"]["semester_plan"]["terms"]
    before = {tp["term"]: sorted(c["code"] for c in tp["courses"]) for tp in a[1:]}
    after = {tp["term"]: sorted(c["code"] for c in tp["courses"]) for tp in b}
    assert before == after


def test_a_third_year_can_switch_to_research_after_the_core_courses_are_done(first_year):
    """The journey's year-3 switch to Research / Masters was refused: thermodynamics' course (CHE221) was already
    done with mastery short of the target, and research methods has no course, so the validator saw "no path"."""
    svc, structure = first_year
    svc.replan("S2003", "initial", now=NOW)
    closes = ["2026-11-20", "2027-05-12", "2027-11-28", "2028-05-12"]
    for i, day in enumerate(closes):
        plan = svc.store.load_student("S2003").plans.current()
        terms = plan.semester_plan.terms
        cur = svc.store.load_student("S2003").profile.current_courses
        nxt = [c.code for c in terms[1].courses] if len(terms) > 1 else []
        svc.update_record("S2003", completed=[{"code": c, "grade": "B", "term": terms[0].term} for c in cur],
                          current_courses=nxt, close_term=True, now=f"{day}T10:00:00+05:30")
    r = svc.switch_goal("S2003", "g_research_masters", "g_research", "2029-06-30", now="2028-09-04T21:00:00+05:30")
    r = svc.replan("S2003", "goal.changed", "2028-09-04T21:00:00+05:30")  # switch_goal writes only the goal
    assert r["validation_ok"], r["validation"]
    assert any(g.profile_ref == "g_research_masters" for g in svc.store.load_student("S2003").goals.current())


def test_an_undecided_students_first_goal_is_primary_and_a_switch_replaces_it(first_year):
    """The journey: S2003 had no goal, added SDE (it went in as a secondary goal), then switched to Research. The
    switch closed no primary goal (there was none), left SDE active, and the stack had no GOAL_PRIMARY entry, so the
    solver gave the research goal no weight at all."""
    from recommendation_system.src.replan import ensure_primary_stream
    from recommendation_system.src.models import GoalInstance

    svc, _ = first_year
    svc.replan("S2003", "initial", now=NOW)
    goals = svc.store.load_student("S2003").goals
    assert "GOAL_PRIMARY" not in goals.stream_order()  # the survey seed of an undecided student
    goals.active_goals.append(GoalInstance(goal_id="g_sde", profile_ref="g_software_sde", status="ACTIVE",
                                           stream="GOAL_SECONDARY"))  # as the old GOAL.add wrote it
    svc.store.save_goals("S2003", goals)
    svc.switch_goal("S2003", "g_research_masters", "g_research", "2027-06-30", now="2026-09-01T10:00:00+05:30")
    g = svc.store.load_student("S2003").goals
    assert [x.profile_ref for x in g.current()] == ["g_research_masters"]
    assert g.stream_order()[0] == "GOAL_PRIMARY"
    ensure_primary_stream(g)  # idempotent
    assert [s.stream for s in g.priority_stack].count("GOAL_PRIMARY") == 1


def test_goal_critical_electives_come_as_early_as_their_rules_allow(first_year, monkeypatch):
    """Journey P10: the template's open-elective slots (semesters 6-8) were matched before any goal stage, so a
    software student's CS electives always came after the intern season. The goal-early pass re-times the same
    courses: the course set and credits stay, each goal-critical elective moves no later, and the plan still
    passes every rule."""
    from recommendation_system.src import semester_solver as SS

    svc, _ = first_year

    def plan(enabled: bool) -> tuple[dict[str, int], bool]:
        monkeypatch.setattr(SS, "goal_early_settings", lambda: {"enabled": enabled, "types": ["DE", "OE"],
                                                                "min_weight": 0.3})
        r = svc.switch_goal("S2003", "g_software_sde", f"g_sde_{int(enabled)}", "2027-06-30", now="2026-08-05T21:00:00+05:30")
        r = svc.replan("S2003", "goal.changed", "2026-08-05T21:00:00+05:30")
        terms = svc.store.load_student("S2003").plans.current().semester_plan.terms
        return {c.code: i for i, t in enumerate(terms) for c in t.courses}, r["validation_ok"]

    svc.replan("S2003", "initial", now=NOW)
    late, ok_late = plan(False)
    early, ok_early = plan(True)
    assert ok_late and ok_early and set(late) == set(early)
    kb = svc.store.load_kb()
    ess = {q.skill_id for q in {g.id: g for g in kb.competency.goal_profiles}["g_software_sde"].requirements
           if q.essential}
    teach = {t.course_code: {x.skill_id for x in t.teaches} for t in kb.competency.topics if t.course_code}
    critical = [c for c in early if teach.get(c, set()) & ess and
                {x.code: x for x in kb.structure.courses}[c].type in ("DE", "OE")]
    assert critical and all(early[c] <= late[c] for c in critical)
    assert sum(early[c] for c in critical) < sum(late[c] for c in critical)


def test_a_registration_preview_saves_nothing(first_year):
    """Add or drop a course from the Plan card: the dry run returns the replan it would cause, and the profile,
    the plan versions and the pipeline cache stay as they were until the student confirms (to-do board item)."""
    svc, _ = first_year
    svc.replan("S2003", "initial", now=NOW)
    before = svc.store.load_student("S2003")
    cur = list(before.profile.current_courses)
    out = svc.update_record("S2003", current_courses=cur[1:], dry_run=True, now=NOW)
    assert out["dry_run"] and not out["replan"]["committed"]
    assert out["profile"]["current_courses"] == cur[1:]
    after = svc.store.load_student("S2003")
    assert after.profile.current_courses == cur
    assert after.plans.current_plan_version == before.plans.current_plan_version
    # the confirmed change is the same call without dry_run
    svc.update_record("S2003", current_courses=cur[1:], now=NOW)
    assert svc.store.load_student("S2003").profile.current_courses == cur[1:]


def test_a_students_add_or_drop_is_refused_when_a_registration_rule_fails(first_year):
    """The planner leaves out a course it cannot place, so a student's own change is checked course by course."""
    from recommendation_system.src.models import earliest_semester_for
    from recommendation_system.src.service import RecServiceError

    svc, _ = first_year
    svc.replan("S2003", "initial", now=NOW)
    prof = svc.store.load_student("S2003").profile
    cur, graph, pid = list(prof.current_courses), svc.orch.engine.graph, prof.programme_id
    kind = prof.current_term.split("-")[1]
    spare = [(c, x) for c, x in sorted(graph.courses.items()) if c not in cur and c not in prof.completed_codes]
    not_offered = next(c for c, x in spare if kind not in x.offered_in)
    too_early = next(c for c, x in spare if kind in x.offered_in and earliest_semester_for(x, pid) >= 5)
    needs_more = next(c for c, x in spare if kind in x.offered_in and not graph.prereqs_satisfied(c, set()))

    for code, rule in ((not_offered, "NOT_OFFERED"), (too_early, "EARLIEST_SEMESTER"), (needs_more, "6.1.1-PREREQ")):
        out = svc.update_record("S2003", current_courses=cur + [code], dry_run=True, student_change=True, now=NOW)
        assert rule in {p["rule"] for p in out["registration"]["problems"] if code in p["courses"]}, code
        assert "replan" not in out
        with pytest.raises(RecServiceError):
            svc.update_record("S2003", current_courses=cur + [code], student_change=True, now=NOW)
    out = svc.update_record("S2003", current_courses=[], dry_run=True, student_change=True, now=NOW)
    assert [p["rule"] for p in out["registration"]["problems"]] == ["6.1.5-MIN-LOAD"]
    assert svc.store.load_student("S2003").profile.current_courses == cur  # nothing refused was saved
    keep = svc.update_record("S2003", current_courses=cur, dry_run=True, replan=False, student_change=True, now=NOW)
    assert not keep["registration"]["problems"]  # registered courses are not checked again
    # the academic office and onboarding record facts: not the student's change, not checked
    svc.update_record("S2003", current_courses=cur + [not_offered], replan=False, now=NOW)
    assert not_offered in svc.store.load_student("S2003").profile.current_courses
