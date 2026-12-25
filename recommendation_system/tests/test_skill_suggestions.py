"""Goals tab: skills that can be added next, and a student's chosen (focus) skills."""
import pytest

from .conftest import NOW, file_service

N = NOW.isoformat()


def first_student(svc):
    for row in svc.list_students()["students"]:
        sid = row["student_id"] if isinstance(row, dict) else row
        svc.replan(sid, now=N)
        if svc.skill_suggestions(sid)["suggestions"]:
            return sid
    raise AssertionError("no sample student has a suggestion")


def test_suggestions_are_unplanned_gap_skills_with_groundwork_done(data_dir):
    svc = file_service(data_dir)
    sid = first_student(svc)
    out = svc.skill_suggestions(sid)
    gaps = {g["skill_id"] for g in svc.get_gaps(sid)["gaps"]}
    planned = {k for i in svc.get_plan(sid, part="weekly")["plan"]["weekly_plan"]["items"] for k in i["skill_ids"]}
    for s in out["suggestions"]:
        assert s["skill_id"] in gaps and s["skill_id"] not in planned
        assert s["name"] and all(p["met"] for p in s["prerequisites"])


def test_excluded_skill_is_not_suggested(data_dir):
    svc = file_service(data_dir)
    sid = first_student(svc)
    skill = svc.skill_suggestions(sid)["suggestions"][0]["skill_id"]
    svc.update_preferences(sid, {"excluded_skills": [skill]}, now=N)
    assert skill not in [s["skill_id"] for s in svc.skill_suggestions(sid)["suggestions"]]


def test_an_added_skill_is_a_short_term_goal_in_the_plan(data_dir):
    """There are no focus skills: adding a skill makes a short-term goal (a bucket of one skill, a deadline), and its
    topics are planned at prep hours."""
    svc = file_service(data_dir)
    sid = first_student(svc)
    skill = svc.skill_suggestions(sid)["suggestions"][0]["skill_id"]
    out = svc.add_short_goal(sid, "short_one", [{"skill_id": skill, "target_level": 3}], "2027-03-31", now=N)
    assert out["replan"]["committed"], out["replan"]["validation"]
    goals = svc._student(sid).goals.current()
    assert [g.goal_id for g in goals if g.horizon == "short"] == ["short_one"]
    items = svc.get_plan(sid, part="weekly")["plan"]["weekly_plan"]["items"]
    mine = {tid for tid, _ in svc.orch.engine.graph.topics_by_skill[skill]}
    assert any(i["ref_id"] in mine for i in items if i["kind"] == "study")
    with pytest.raises(Exception):
        svc.add_short_goal(sid, "short_two", [{"skill_id": skill, "target_level": 3}], "2020-01-01", now=N)


def test_removing_a_skill_takes_its_study_out_of_the_week(data_dir):
    """Goals tab: an added skill is a short-term goal, "Remove skill" is excluded_skills. Both replans commit, and a
    removed skill's blocks leave the week, whether it came from the main goal or was added."""
    svc = file_service(data_dir)
    sid = first_student(svc)

    def studied():
        items = svc.get_plan(sid, part="weekly")["plan"]["weekly_plan"]["items"]
        return {i["reason_trace"]["gap_skill"] for i in items if i["kind"] in ("study", "check")}

    added = svc.skill_suggestions(sid)["suggestions"][0]
    planned = sorted(studied())[0]
    out = svc.add_short_goal(sid, "short_one", [{"skill_id": added["skill_id"], "target_level": added["target"]}],
                             "2027-03-31", now=N)
    assert out["replan"]["committed"] and added["skill_id"] in studied()
    for skill in (added["skill_id"], planned):
        had = svc._student(sid).preferences.excluded_skills
        out = svc.update_preferences(sid, {"excluded_skills": [*had, skill]}, now=N)
        assert out["replan"]["committed"], out["replan"]["validation"]
        assert skill not in studied()
