"""Electives by the slot each fills for the student (D137): own department = DE, other departments = OE."""
import pytest

from recommendation_system.src.models import student_dept_of
from recommendation_system.src.service import RecServiceError

from .conftest import NOW, file_service

N = NOW.isoformat()


def _sid(svc):
    row = svc.list_students()["students"][0]
    return row["student_id"] if isinstance(row, dict) else row


def test_slots_follow_the_students_department(data_dir):
    svc = file_service(data_dir)
    sid = _sid(svc)
    out = svc.elective_options(sid, now=N, limit=50)
    own = student_dept_of(out["programme_id"])
    g = svc.orch.engine.graph
    done = set(svc._student(sid).profile.completed_codes)
    assert set(out["groups"]) == {"DE", "OE"}
    for slot, grp in out["groups"].items():
        assert "credits_left" in grp
        for c in grp["courses"]:
            dept = (g.courses[c["code"]].dept or "").upper()
            assert (dept == own) == (slot == "DE"), (c["code"], dept, own, slot)
            assert c["code"] not in done and c["fit"] > 0
            assert c["eligible"] or c["missing_prereqs"] is not None
    for grp in out["groups"].values():  # ranked: eligible first, then by fit
        rows = grp["courses"]
        keys = [(not r["eligible"], -r["fit"]) for r in rows]
        assert keys == sorted(keys)


def test_slot_and_topic_filter(data_dir):
    svc = file_service(data_dir)
    sid = _sid(svc)
    assert set(svc.elective_options(sid, slot="OE", now=N)["groups"]) == {"OE"}
    out = svc.elective_options(sid, topic="machine learning", now=N, limit=50)
    for grp in out["groups"].values():
        for c in grp["courses"]:
            text = (c["title"] + " " + " ".join(c["teaches"])).lower().replace(" ", "")
            assert "machine" in text and "learning" in text
    with pytest.raises(RecServiceError):
        svc.elective_options(sid, slot="DC", now=N)


def test_course_slots_match_elective_options(data_dir):
    svc = file_service(data_dir)
    sid = _sid(svc)
    out = svc.elective_options(sid, now=N, limit=3)
    codes = [c["code"] for grp in out["groups"].values() for c in grp["courses"]]
    slots = svc.course_slots(sid, codes + ["NOPE123"])["courses"]
    assert slots["NOPE123"] is None
    for grp_slot, grp in out["groups"].items():
        for c in grp["courses"]:
            assert slots[c["code"]]["slot"] == grp_slot
