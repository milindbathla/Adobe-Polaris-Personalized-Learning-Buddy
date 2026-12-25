"""Phase 4: replan orchestrator, PlanDiff, commit, and the two spec scenarios."""
import json
from datetime import date, timedelta

from recommendation_system.src.models import TopicMastery
from recommendation_system.src.plandiff import compute_plan_diff
from recommendation_system.src.replan import ReplanOrchestrator, switch_primary_goal

from .conftest import edit_json

SID = "S1024"


def _read(data_dir, name):
    # the calendar is the Calendar Object's file (D36); everything else is the recommender's own
    folder = "calendar" if name == "calendar.json" else "students"
    return json.loads((data_dir / folder / SID / name).read_text(encoding="utf-8"))


def test_initial_plan_commits_plans_and_calendar(store, data_dir, now):
    version_before = _read(data_dir, "calendar.json")["version"]
    orch = ReplanOrchestrator(store)
    res = orch.handle(SID, "initial", now)
    assert res.committed and res.validation.ok
    assert res.stages_run == ["gap", "candidates", "score", "semester", "weekly"]
    plans = _read(data_dir, "plans.json")
    assert plans["current_plan_version"] == 1 and len(plans["plans"]) == 1
    cal = _read(data_dir, "calendar.json")
    # the blocks this sync created (the shared sample also holds a seeded study block, created_by SYSTEM)
    blocks = [e for e in cal["active_events"] if e["source"] == "PLANNER" and e.get("created_by") == "PLANNER"]
    # only the calendar weeks are written; the later weeks (to the goal's deadline) are the plan's outline
    weekly = res.plan.weekly_plan
    assert len(weekly.calendar_weeks) == 2 and len(weekly.horizon_weeks) > 2
    assert len(blocks) == len([i for i in weekly.items if i.week in weekly.calendar_weeks])
    assert all(e["type"] == "STUDY_BLOCK" and e["plan_version"] == 1 for e in blocks)
    assert cal["version"] > version_before
    # non-planner events are untouched
    assert {e["event_id"] for e in cal["active_events"] if e["source"] != "PLANNER"} >= {
        "evt_course_che211_q2", "evt_gym"}
    assert res.diff.from_version is None and res.diff.blocks_created


def test_calendar_change_only_reruns_weekly(store, data_dir, now):
    """Selective invalidation: a personal event reruns only the weekly scheduler."""
    orch = ReplanOrchestrator(store)
    first = orch.handle(SID, "initial", now)

    def add_event(cal):
        cal["active_events"].append({  # the Calendar Object's own event schema (D36)
            "event_id": "evt_dinner", "student_id": SID, "type": "MISC", "title": "Dinner",
            "start": "2027-02-16T18:00:00+05:30", "end": "2027-02-16T22:00:00+05:30",
            "busy": "BUSY", "lock": "SOFT", "status": "SCHEDULED", "source": "USER", "created_by": "STUDENT"})
    edit_json(data_dir / "calendar" / SID / "calendar.json", add_event)

    res = orch.handle(SID, "calendar.changed", now)
    assert res.stages_run == ["weekly"]
    assert res.plan.semester_plan == first.plan.semester_plan
    assert res.committed and res.plan.plan_version == 2
    tue = [i for i in res.plan.weekly_plan.items if i.scheduled_time.date() == date(2027, 2, 16)
           and i.scheduled_time.hour >= 18]
    assert tue == []
    assert res.diff.blocks_moved or res.diff.blocks_cancelled
    assert not res.diff.courses_added and not res.diff.courses_removed
    # bi-temporal history: v1 closed, v2 open
    plans = _read(data_dir, "plans.json")
    assert plans["plans"][0]["invalid_at"] is not None and plans["plans"][1]["invalid_at"] is None
    cal = _read(data_dir, "calendar.json")
    # a superseded block: CANCELLED on the Calendar Object (the old private calendar moved it to history as RESCHEDULED)
    assert any(e.get("status") in ("CANCELLED", "RESCHEDULED") and e.get("source") == "PLANNER"
               for e in cal["active_events"] + cal["event_history"])
    assert all(e["plan_version"] == 2 for e in cal["active_events"] if e["source"] == "PLANNER"
               and e.get("created_by") == "PLANNER" and e.get("status", "SCHEDULED") == "SCHEDULED")


def test_cold_start_calendar_change_reuses_persisted_semester_plan(store, now):
    ReplanOrchestrator(store).handle(SID, "initial", now)
    fresh = ReplanOrchestrator(store)  # new process: empty cache
    res = fresh.handle(SID, "calendar.changed", now)
    assert "semester" not in res.stages_run and "weekly" in res.stages_run


def test_priority_reorder_reruns_everything(store, data_dir, now):
    orch = ReplanOrchestrator(store)
    first = orch.handle(SID, "initial", now)

    def reorder(goals):
        goals["priority_stack"] = [
            {"stream": "GOAL_PRIMARY", "weight": 0.40}, {"stream": "GRADUATION", "weight": 0.30},
            {"stream": "BACKLOG", "weight": 0.20}, {"stream": "CPI", "weight": 0.05},
            {"stream": "WELLBEING", "weight": 0.05}]
    edit_json(data_dir / "students" / SID / "goals.json", reorder)
    res = orch.handle(SID, "priority.reordered", now)
    assert res.stages_run == ["gap", "candidates", "score", "semester", "weekly"]
    assert res.plan.trigger == "PRIORITY_SWITCH"
    # importance only decides clashes and spare time now (D112); the goal's dated work keeps its pace either way
    assert res.plan.weekly_plan.budget_minutes.get("GOAL_PRIMARY", 0) >= \
        first.plan.weekly_plan.budget_minutes.get("GOAL_PRIMARY", 0) > 0


def test_invalid_plan_is_not_committed(store, data_dir, now):
    # a credit cap below this term's registrations: the registered term breaks it, so the plan is invalid
    edit_json(data_dir / "kb" / "rules.json", lambda r: r.update(max_credits_per_term=2))
    res = ReplanOrchestrator(store).handle(SID, "initial", now)
    assert not res.committed and not res.validation.ok
    assert _read(data_dir, "plans.json")["current_plan_version"] == 0


def test_plan_diff_reports_course_moves(engine, now):
    plan, _ = engine.build_plan(SID, now)
    other = plan.model_copy(deep=True)
    other.plan_version = 2
    t1, t2 = other.semester_plan.terms[1], other.semester_plan.terms[2]
    moved = next(c for c in t1.courses if c.slot == "OE")
    t1.courses.remove(moved)
    t2.courses.append(moved)
    t1.total_credits -= moved.credits
    t2.total_credits += moved.credits
    d = compute_plan_diff(plan, other, engine.graph)
    assert d.courses_moved == [{"code": moved.code, "from_term": t1.term, "to_term": t2.term}]
    assert d.credit_load_delta == {t1.term: -moved.credits, t2.term: moved.credits}
    assert any("Moved" in e for e in d.explanations)
    assert compute_plan_diff(plan, plan, engine.graph).explanations == ["No changes to the plan."]


# --------------------------------------------------------------------------
# Spec scenario 1: career switch Software -> GATE
# --------------------------------------------------------------------------
def test_scenario_career_switch_software_to_gate(store, data_dir, now):
    orch = ReplanOrchestrator(store)
    before = orch.handle(SID, "initial", now)
    sde_courses = {c.code for tp in before.plan.semester_plan.terms for c in tp.courses}
    assert "CS203" in sde_courses  # web development elective for the SDE goal

    switch_primary_goal(store, SID, "g_gate_che", "g_gate_2028", date(2028, 2, 5), now)
    res = orch.handle(SID, "goal.changed", now)

    # 1. everything is invalidated
    assert res.stages_run == ["gap", "candidates", "score", "semester", "weekly"]
    assert res.validation.ok, [(i.code, i.message) for i in res.validation.issues]
    assert res.committed and res.plan.active_goal_refs == ["g_gate_che"]
    # 2. carry-over vs dropped skills
    assert "sk_eng_math" in res.diff.carry_over_skills
    assert "sk_web_dev" in res.diff.dropped_skills
    assert "sk_distillation" in res.diff.new_skills
    # 3. software electives dropped, GATE-relevant work scheduled
    after = {c.code for tp in res.plan.semester_plan.terms for c in tp.courses}
    assert "CS203" not in after
    assert {"code": "CS203", "term": "2028-ODD"} in res.diff.courses_removed
    goal = [i for i in res.plan.weekly_plan.items if i.stream == "GOAL_PRIMARY"]
    goal_items = {i.ref_id for i in goal}
    # both horizon weeks are exam-dampened on the shared calendar (a HARD quiz, then the mid-sem window), so the
    # 120-minute mock may not fit; what is scheduled must be GATE work, none of it software
    gate = {r.skill_id for g in store.load_kb().competency.goal_profiles if g.id == "g_gate_che"
            for r in g.requirements}
    assert goal and all(set(i.skill_ids) & gate for i in goal), [(i.ref_id, i.skill_ids) for i in goal]
    assert not goal_items & {"vid_html_js", "itm_webpage_project", "asmt_dsa_quiz"}
    # 4. plain-English diff for the conversation agent
    assert any("No longer targeted" in e for e in res.diff.explanations)
    # 5. persisted
    goals = _read(data_dir, "goals.json")
    old = next(g for g in goals["active_goals"] if g["goal_id"] == "g_sde_prep")
    assert old["invalid_at"] is not None and old["status"] == "REPLACED"
    assert _read(data_dir, "plans.json")["current_plan_version"] == 2


# --------------------------------------------------------------------------
# Spec scenario 2: weak quiz feedback recovery
# --------------------------------------------------------------------------
def test_scenario_weak_quiz_recovery(store, data_dir, now):
    orch = ReplanOrchestrator(store)
    before = orch.handle(SID, "initial", now)
    assert not [i for i in before.plan.weekly_plan.items if "RECENT_FAIL_REMEDIATION" in i.reason_trace.rule_ids]

    # Mastery Engine (external): 1/3 on a distillation quiz -> lower confidence, emit event
    st = store.load_student(SID)
    st.mastery.topics["t_mccabe_thiele"] = TopicMastery(p_mastery=0.25, recent_fail=True)
    st.mastery.skills.setdefault("sk_distillation", st.mastery.skill("sk_distillation")).p_mastery = 0.15
    store.save_mastery(SID, st.mastery)

    res = orch.handle(SID, "evidence.recorded", now)
    assert res.stages_run[0] == "gap" and "semester" not in res.stages_run and res.stages_run[-1] == "weekly"
    assert res.plan.semester_plan == before.plan.semester_plan
    assert res.committed

    # D112: the failed topic is re-studied (its unmastered prerequisites first), due within remediation_due_days
    remedial = [i for i in res.plan.weekly_plan.items if "RECENT_FAIL_REMEDIATION" in i.reason_trace.rule_ids]
    assert remedial, "study of the failed topic should be planned"
    assert any("t_mccabe_thiele" in i.topic_ids for i in res.plan.weekly_plan.items if i.kind == "study")
    targeted = min(remedial, key=lambda i: i.scheduled_time)
    assert targeted.scheduled_time < now + timedelta(days=14)
