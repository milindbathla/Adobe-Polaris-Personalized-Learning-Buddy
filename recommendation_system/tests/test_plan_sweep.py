"""Plan sweep (docs/SIMULATION_OPEN_PROBLEMS.md RC3 gate).

Twenty targeted tests passed while every exam-week replan was refused: a revision block for a course with no mapped
skill had no gap skill, and the validator refused the whole plan (CHE_SDE_Y1, C-A). This sweep builds plans over the
combinations a student actually hits (exam timing x goal set x courses with or without a mapped skill) and asserts
the invariants instead of one scenario:

* no weekly item ever lacks a reason trace (TRACEABILITY_ERROR);
* an exam week adds no violation the same student's plan without the exam week does not already have;
* an exam starting within the revision lead time puts revision blocks for the registered courses in the plan.
"""
from __future__ import annotations

import json
from datetime import datetime, time, timedelta

import pytest

from recommendation_system.src.graph import KnowledgeGraph
from recommendation_system.src.pipeline import RecommendationEngine

from .conftest import edit_json

SID = "S1024"
OFFSETS = (-2, 3, 10)  # exam started 2 days ago / starts in 3 days / starts after the revision lead time
GOAL_SETS = {
    "sde": [("g_software_sde", "ACTIVE")],
    "sde_paused": [("g_software_sde", "PAUSED")],
    "none": [],
    "sde_gate": [("g_software_sde", "ACTIVE"), ("g_gate_che", "ACTIVE")],
}


def _set_goals(data_dir, goals, now):
    def fn(d):
        d["active_goals"] = [{
            "goal_id": f"g_{i}_{ref}", "profile_ref": ref, "target_date": "2028-08-01", "status": status,
            "stream": "GOAL_PRIMARY" if i == 0 else "GOAL_SECONDARY", "valid_from": "2027-01-10T00:00:00Z",
            "invalid_at": now.isoformat() if status == "PAUSED" else None} for i, (ref, status) in enumerate(goals)]
    edit_json(data_dir / "students" / SID / "goals.json", fn)


def _add_exam(data_dir, now, offset):
    d0 = (now + timedelta(days=offset)).date()
    tz = now.tzinfo
    ev = {"id": f"exam-{offset}", "event_id": f"evt_sweep_exam_{offset}", "student_id": SID, "type": "ACADEMIC",
          "subtype": "MID_SEM_EXAM", "title": "Mid Semester Examination",
          "start": datetime.combine(d0, time(0, 0), tz).isoformat(),
          "end": datetime.combine(d0 + timedelta(days=5), time(23, 59, 59), tz).isoformat(), "all_day": True,
          "rrule": None, "busy": "FREE", "lock": "HARD",
          "links": {"course_code": None, "topic_ids": [], "skill_ids": [], "goal_ids": []},
          "prep": {"lead_days": 0, "est_hours": 0.0}, "impact": {"goal_hours_factor": 0.5}, "status": "SCHEDULED",
          "source": "ACADEMIC_SYNTHETIC", "created_by": "INSTITUTE", "plan_version": None, "version": 1,
          "valid_from": "2027-01-05T00:00:00+00:00", "invalid_at": None}
    edit_json(data_dir / "calendar" / SID / "calendar.json", lambda c: c["active_events"].append(ev))


def _build(store, now):
    plan, report = RecommendationEngine(store).build_plan(SID, now)
    return plan, {i.code for i in report.issues}


def _revision(plan):
    return [it for it in (plan.weekly_plan.items if plan.weekly_plan else [])
            if "EXAM_REVISION" in (it.reason_trace.rule_ids if it.reason_trace else [])]


@pytest.mark.parametrize("mapped", [True, False], ids=["skills_mapped", "no_skill_mapped"])
@pytest.mark.parametrize("goal_set", list(GOAL_SETS))
def test_plans_stay_valid_across_exam_timing_goals_and_skill_mapping(data_dir, store, now, monkeypatch, goal_set,
                                                                     mapped):
    if not mapped:
        monkeypatch.setattr(KnowledgeGraph, "primary_skill", lambda self, code: None)
    _set_goals(data_dir, GOAL_SETS[goal_set], now)
    base = (data_dir / "calendar" / SID / "calendar.json").read_text(encoding="utf-8")
    _, base_codes = _build(store, now)
    assert "TRACEABILITY_ERROR" not in base_codes
    for off in OFFSETS:
        (data_dir / "calendar" / SID / "calendar.json").write_text(base, encoding="utf-8")
        _add_exam(data_dir, now, off)
        plan, codes = _build(store, now)
        where = f"{goal_set}, exam in {off} days"
        assert "TRACEABILITY_ERROR" not in codes, where
        assert codes <= base_codes, f"{where}: the exam week added {sorted(codes - base_codes)}"
        rev = _revision(plan)
        if off <= 7:
            assert rev, f"{where}: no revision blocks"
            assert all(it.reason_trace.gap_skill for it in rev), where
        assert not getattr(plan, "dropped_items", None), f"{where}: items dropped: {plan.dropped_items}"
