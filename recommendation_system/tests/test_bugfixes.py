"""Regression tests for the 3 shipped-code bugs from the Refactor section (8.7 step 1).

Results are also written to ``test_results/6_bugfixes_results.json`` (see conftest.py).
"""
import importlib.util
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from recommendation_system.src.calendar_view import week_start
from recommendation_system.src.graph import JSONGraphLoader
from recommendation_system.src.models import Plan, SemesterCourse, SemesterPlan, TermPlan
from recommendation_system.src.replan import GoalSwitchError, ReplanOrchestrator, switch_primary_goal
from recommendation_system.src.semester_solver import SemesterSolver

from .conftest import edit_json

SID = "S1024"
REPO = Path(__file__).resolve().parents[2]


def _cal_path(data_dir):
    return data_dir / "calendar" / SID / "calendar.json"  # the Calendar Object's file (D36)


def _cal(data_dir):
    return json.loads(_cal_path(data_dir).read_text(encoding="utf-8"))


def _planner_blocks(cal):
    # blocks the planner's sync wrote (the shared sample also seeds a study block, created_by SYSTEM)
    return [e for e in cal["active_events"] if e.get("type") == "STUDY_BLOCK" and e.get("source") == "PLANNER"
            and e.get("created_by") == "PLANNER"]


def _student_edit(data_dir, event_id, **patch):
    """Simulate the Calendar Object's update_event: archive old copy, bump version."""
    def apply(cal):
        for i, ev in enumerate(cal["active_events"]):
            if ev["event_id"] == event_id:
                cal["event_history"].append(dict(ev, invalid_at="2027-02-15T08:30:00+05:30"))
                new = dict(ev, **patch)
                new["version"] = ev.get("version", 1) + 1
                cal["active_events"][i] = new
                return
        raise KeyError(event_id)
    edit_json(_cal_path(data_dir), apply)


def _first_study_block(data_dir, res):
    item = next(i for i in res.plan.weekly_plan.items if i.kind == "study")
    ev = next(e for e in _planner_blocks(_cal(data_dir)) if e["event_id"].startswith(f"evt_study_{item.rec_id}_"))
    return item, ev


# ==========================================================================
class TestBug1PinnedBlocks:
    """Bug 1: study blocks the student moved/pinned were overwritten on replan."""

    def test_moved_block_survives_replan(self, store, data_dir, now):
        """A block the student moved (version bumped) keeps its new time after replan, is not duplicated, and nothing overlaps it."""
        orch = ReplanOrchestrator(store)
        first = orch.handle(SID, "initial", now)
        item, ev = _first_study_block(data_dir, first)
        new_start = datetime(2027, 2, 17, 15, 0, tzinfo=now.tzinfo)  # Wed afternoon, outside study windows
        _student_edit(data_dir, ev["event_id"], start=new_start.isoformat(),
                      end=(new_start + timedelta(minutes=item.minutes)).isoformat())

        res = orch.handle(SID, "calendar.changed", now)
        assert res.committed and res.validation.ok, [i.message for i in res.validation.issues]

        kept = [e for e in _cal(data_dir)["active_events"] if e["event_id"] == ev["event_id"]]
        # the calendar writes datetimes with a space separator: compare instants, not strings
        assert len(kept) == 1 and datetime.fromisoformat(kept[0]["start"]) == new_start
        pinned = [i for i in res.plan.weekly_plan.items if i.pinned]
        assert [(p.ref_id, p.scheduled_time) for p in pinned] == [(item.ref_id, new_start)]
        assert "STUDENT_PINNED" in pinned[0].reason_trace.rule_ids
        assert pinned[0].reason_trace.gap_skill == item.reason_trace.gap_skill  # trace recovered
        # the pinned block is not scheduled a second time (a topic may have more blocks: its other study time),
        # and nothing overlaps it
        recs = [i.rec_id for i in res.plan.weekly_plan.items]
        assert len(recs) == len(set(recs)) and recs.count(item.rec_id) <= 1
        p_end = new_start + timedelta(minutes=item.minutes)
        for other in res.plan.weekly_plan.items:
            if other is not pinned[0]:
                o_end = other.scheduled_time + timedelta(minutes=other.minutes)
                assert not (other.scheduled_time < p_end and new_start < o_end), other.rec_id

    def test_lock_raised_block_is_kept_in_place(self, store, data_dir, now):
        """A block whose lock the student raised to HARD stays at its time and is not reported as moved/cancelled."""
        orch = ReplanOrchestrator(store)
        first = orch.handle(SID, "initial", now)
        item, ev = _first_study_block(data_dir, first)
        edit_json(_cal_path(data_dir), lambda cal: next(
            e for e in cal["active_events"] if e["event_id"] == ev["event_id"]).update(lock="HARD"))

        res = orch.handle(SID, "calendar.changed", now)
        assert res.committed
        assert ev["event_id"] in {e["event_id"] for e in _cal(data_dir)["active_events"]}
        pinned = [i for i in res.plan.weekly_plan.items if i.pinned]
        assert len(pinned) == 1 and pinned[0].scheduled_time == item.scheduled_time
        # a pinned block is not reported as moved or cancelled
        moved = {(b["kind"], b["ref_id"]) for b in res.diff.blocks_moved + res.diff.blocks_cancelled}
        assert (item.kind, item.ref_id) not in moved

    def test_unpinned_blocks_are_still_replanned(self, store, data_dir, now):
        """Untouched planner blocks are still archived (RESCHEDULED) and replaced; only the pinned one is kept."""
        orch = ReplanOrchestrator(store)
        first = orch.handle(SID, "initial", now)
        _, ev = _first_study_block(data_dir, first)
        edit_json(_cal_path(data_dir), lambda cal: next(
            e for e in cal["active_events"] if e["event_id"] == ev["event_id"]).update(lock="SOFT"))
        before = {e["event_id"] for e in _planner_blocks(_cal(data_dir))} - {ev["event_id"]}

        orch.handle(SID, "calendar.changed", now)
        cal = _cal(data_dir)
        live = {e["event_id"] for e in _planner_blocks(cal) if e.get("status", "SCHEDULED") == "SCHEDULED"}
        assert before.isdisjoint(live)  # every v1 block except the pinned one was replaced
        # the Calendar Object keeps a superseded block as CANCELLED (the old private calendar moved it to history
        # as RESCHEDULED); either way it is no longer live, and the pinned block is untouched
        gone = {e["event_id"] for e in cal["active_events"] + cal["event_history"]
                if e.get("status") in ("CANCELLED", "RESCHEDULED")}
        assert before <= gone and ev["event_id"] not in gone and ev["event_id"] in live

    def test_block_moved_to_a_later_week_is_not_planned_again_before_it(self, store, data_dir, now):
        """S5098 moved the Python block from today to next week ("not Python first") and the replan put the same
        topics back on today: a pinned block counted as study only once its own week was reached."""
        orch = ReplanOrchestrator(store)
        first = orch.handle(SID, "initial", now)
        item, ev = _first_study_block(data_dir, first)
        later = item.scheduled_time + timedelta(days=14)
        _student_edit(data_dir, ev["event_id"], start=later.isoformat(),
                      end=(later + timedelta(minutes=item.minutes)).isoformat())
        res = orch.handle(SID, "calendar.changed", now)
        assert res.committed, [i.message for i in res.validation.issues]
        # its topics start in the moved block's week: none is studied in an earlier week
        early = [(i.scheduled_time, i.topic_ids) for i in res.plan.weekly_plan.items
                 if not i.pinned and i.kind == "study" and set(item.topic_ids) & set(i.topic_ids)
                 and i.scheduled_time < week_start(later)]
        assert not early, early
        assert any(i.pinned and i.scheduled_time == later for i in res.plan.weekly_plan.items)

    def test_pinned_minutes_count_against_budget(self, store, data_dir, now):
        """Pinned minutes are reported in the week budget and the week stays within free time."""
        orch = ReplanOrchestrator(store)
        first = orch.handle(SID, "initial", now)
        item, ev = _first_study_block(data_dir, first)
        _student_edit(data_dir, ev["event_id"], lock="SOFT")
        res = orch.handle(SID, "calendar.changed", now)
        week = next(w for w in res.plan.weekly_plan.per_week if w.week == item.week)
        assert week.budget_minutes["pinned"] == item.minutes
        assert week.scheduled_minutes <= week.free

    def test_untraceable_pinned_block_is_kept(self, store, data_dir, now):
        """A student-created planner block with no matching plan item is kept as a 'pinned' item and the plan still validates."""
        orch = ReplanOrchestrator(store)
        orch.handle(SID, "initial", now)

        def add(cal):
            cal["active_events"].append({
                "event_id": "evt_study_custom_by_student", "student_id": SID, "type": "STUDY_BLOCK",
                "title": "My own revision", "start": "2027-02-16T15:00:00+05:30",
                "end": "2027-02-16T16:00:00+05:30", "busy": "BUSY", "lock": "SOFT",
                "links": {"topic_ids": ["t_vle"], "skill_ids": ["sk_vle"]}, "status": "SCHEDULED",
                "source": "PLANNER", "created_by": "STUDENT", "version": 1})
        edit_json(_cal_path(data_dir), add)
        res = orch.handle(SID, "calendar.changed", now)
        assert res.committed and res.validation.ok, [i.message for i in res.validation.issues]
        pinned = [i for i in res.plan.weekly_plan.items if i.pinned]
        assert [(p.kind, p.minutes) for p in pinned] == [("pinned", 60)]
        assert "evt_study_custom_by_student" in {e["event_id"] for e in _cal(data_dir)["active_events"]}

    def test_written_blocks_match_calendar_object_schema(self, store, data_dir, now):
        """Compatibility: blocks must load in the Calendar Object's own CalendarEvent model."""
        models_py = REPO / "calander object" / "src" / "models.py"
        if not models_py.exists():
            pytest.skip("Calendar Object not present")
        spec = importlib.util.spec_from_file_location("_calendar_object_models", models_py)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod  # needed so pydantic can resolve its forward references
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.modules.pop(spec.name, None)
        ReplanOrchestrator(store).handle(SID, "initial", now)
        blocks = _planner_blocks(_cal(data_dir))
        assert blocks
        for ev in blocks:
            parsed = mod.CalendarEvent.model_validate(ev)
            assert parsed.student_id == SID
            assert set(ev["links"]) <= set(mod.EventLinks.model_fields)  # the schema owns the allowed keys (D79 added ref_id, kind)


# ==========================================================================
class TestBug2TimetableClash:
    """Bug 2: the solver could put two courses with the same timetable slot in one term."""

    def _solve(self, engine, st, now):
        gap = engine.stage_gap(st)
        scored = engine.stage_score(st, gap, engine.stage_candidates(st, gap, now), now)
        return engine.semester_solver.solve(st.profile, st.goals, scored, gap_set=gap)

    def test_plan_has_no_slot_clash(self, engine, student, now):
        """The sample plan never has two courses with the same timetable slot in one term."""
        res = self._solve(engine, student, now)
        assert res.feasible and res.plan.unmet_slot_credits == {}
        for tp in res.plan.terms:
            slots = [engine.graph.courses[c.code].timetable_slot for c in tp.courses]
            assert len(slots) == len(set(slots)), (tp.term, slots)

    def test_shared_slot_forces_separate_terms(self, engine, student, now, store):
        """Giving two co-scheduled electives the same slot forces the solver to separate them, with all slot credits still met."""
        base = self._solve(engine, student, now).plan
        # take two electives the solver currently puts together and give them one slot
        term = next(tp for tp in base.terms if sum(c.slot != "DC" for c in tp.courses) >= 2)
        a, b = [c.code for c in term.courses if c.slot != "DC"][:2]
        kb = store.load_kb()
        shared = next(c.timetable_slot for c in kb.structure.courses if c.code == a)
        for c in kb.structure.courses:
            if c.code == b:
                c.timetable_slot = shared
        engine.graph = JSONGraphLoader().load(kb)
        engine.semester_solver = SemesterSolver(engine.graph)
        res = self._solve(engine, student, now)
        assert res.feasible and res.plan.unmet_slot_credits == {}
        where = {c.code: tp.term for tp in res.plan.terms for c in tp.courses}
        assert where.get(a) is None or where.get(a) != where.get(b), (a, b, where.get(a))

    def test_validator_flags_slot_clash(self, engine, student, now):
        """The independent validator reports a RULE_ERROR for a hand-made plan with a slot clash."""
        plan = Plan(plan_version=1, created_at=now, trigger="TEST", semester_plan=SemesterPlan(terms=[
            TermPlan(term="2027-ODD", total_credits=8, courses=[
                SemesterCourse(code="CHE213", slot="DC", stream="BACKLOG", why="x", credits=4),
                SemesterCourse(code="CHE411", slot="DC", stream="GRADUATION", why="x", credits=4)])]))
        report = engine.validator.validate(plan, student.profile, student.goals, student.mastery)
        assert any("clashes with CHE213 (timetable slot A)" in i.message for i in report.issues)


# ==========================================================================
class TestBug3GoalSwitchValidation:
    """Bug 3: switch_primary_goal accepted any template id / date without checking."""

    def _goals_bytes(self, data_dir):
        return (data_dir / "students" / SID / "goals.json").read_bytes()

    def test_unknown_template_is_rejected_and_nothing_written(self, store, data_dir, now):
        """An unknown goal template raises GoalSwitchError and goals.json is byte-for-byte unchanged."""
        before = self._goals_bytes(data_dir)
        with pytest.raises(GoalSwitchError, match="unknown goal template"):
            switch_primary_goal(store, SID, "g_astronaut", "g_x", date(2028, 1, 1), now)
        assert self._goals_bytes(data_dir) == before

    def test_past_target_date_is_rejected(self, store, data_dir, now):
        """A target date in the past is rejected before anything is written."""
        before = self._goals_bytes(data_dir)
        with pytest.raises(GoalSwitchError, match="in the past"):
            switch_primary_goal(store, SID, "g_gate_che", "g_gate", date(2026, 1, 1), now)
        assert self._goals_bytes(data_dir) == before

    def test_duplicate_goal_id_is_rejected(self, store, data_dir, now):
        """Reusing an existing goal_id is rejected."""
        with pytest.raises(GoalSwitchError, match="already exists"):
            switch_primary_goal(store, SID, "g_gate_che", "g_sde_prep", date(2028, 2, 5), now)

    def test_empty_goal_id_is_rejected(self, store, now):
        """A blank goal_id is rejected."""
        with pytest.raises(GoalSwitchError, match="non-empty"):
            switch_primary_goal(store, SID, "g_gate_che", "  ", date(2028, 2, 5), now)

    def test_valid_switch_still_works(self, store, now):
        """A valid switch still closes the old goal (REPLACED, invalid_at set) and activates the new one."""
        switch_primary_goal(store, SID, "g_gate_che", "g_gate_2028", date(2028, 2, 5), now)
        goals = store.load_student(SID).goals
        assert [g.profile_ref for g in goals.current()] == ["g_gate_che"]
        old = next(g for g in goals.active_goals if g.goal_id == "g_sde_prep")
        assert old.status == "REPLACED" and old.invalid_at is not None
