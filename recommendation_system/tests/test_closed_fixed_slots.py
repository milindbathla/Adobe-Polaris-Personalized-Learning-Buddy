"""A fixed-type course (IC / ESO / SCHEME) another programme owns never fills a slot the student's own template
already fills (UPSC journey simulation, concern C-01).

On the multi-programme KB, PHY115 (IC for AE / CE / BSBE), ESC111M (IC with no template at all) and HSO201 (ESO for
BS_ECO) resolved to IC / ESO for a B.Tech ChE student. The semester solver filled the ChE IC and ESO quotas with
them, MTH113 / MTH114 / ETH111 / PE112 / ESC113 / ESO204 were crowded out and the hard rule 8.2-COMPULSORY
rejected every plan: a new first-year ChE student got no plan at all.
"""
from __future__ import annotations

from recommendation_system.src.models import (Course, Programme, Slot, Structure, close_filled_fixed_slots,
                                              effective_course_type, is_compulsory_for)


def _c(code: str, ty: str, credits: int, tpl: dict, slot_for: dict | None = None, dept: str = "X") -> Course:
    return Course.model_validate({"code": code, "title": code, "dept": dept, "credits": credits, "type": ty,
                                  "template_semesters": tpl, "slot_for": slot_for or {}})


def _structure() -> Structure:
    che = Programme(id="BTECH_CHE", name="ChE", total_credits_required=100,
                    slots=[Slot(id="ic", type="IC", credits=12), Slot(id="eso", type="ESO", credits=11),
                           Slot(id="sc", type="SCHEME", credits=9)])
    cse = Programme(id="BTECH_CSE", name="CSE", total_credits_required=100,
                    slots=[Slot(id="ic", type="IC", credits=6), Slot(id="eso", type="ESO", credits=22)])
    courses = [
        _c("MTH113", "IC", 6, {"BTECH_CHE": 2, "BTECH_CSE": 2}, {"BTECH_CHE": "IC", "BTECH_CSE": "IC"}, "MTH"),
        _c("ETH111", "IC", 6, {"BTECH_CHE": 2}, {"BTECH_CHE": "IC"}, "HSS"),
        _c("PHY115", "IC", 11, {"BTECH_AE": 1}, {"BTECH_AE": "IC"}, "PHY"),   # another programme's core
        _c("ESC111M", "IC", 7, {}, {}, "ESC"),                                  # no template anywhere
        _c("ESO204", "ESO", 11, {"BTECH_CHE": 3}, {"BTECH_CHE": "ESO"}, "ESO"),
        _c("HSO201", "ESO", 11, {"BS_ECO": 3}, {"BS_ECO": "ESO"}, "ECO"),      # an ESO pool course
        _c("ESO207", "ESO", 11, {"BTECH_CSE": 3}, {"BTECH_CSE": "ESO"}, "ESO"),
        _c("ELC111", "SCHEME", 9, {"BTECH_CHE": 1}, {"BTECH_CHE": "SCHEME"}, "ELC"),
        _c("EME201", "SCHEME", 9, {}, {}, "EME"),
        _c("ENG404", "HSS", 9, {}, {}, "ENG"),
    ]
    return Structure(programme=che, programmes=[che, cse], courses=courses)


def test_a_slot_the_template_fills_takes_no_outside_fixed_type_course():
    s = _structure()
    closed = close_filled_fixed_slots(s)
    c = {x.code: x for x in s.courses}
    assert set(closed["BTECH_CHE"]) == {"IC", "ESO", "SCHEME"}
    for code in ("PHY115", "ESC111M", "HSO201", "ESO207", "EME201"):
        assert effective_course_type(c[code], "BTECH_CHE") == "OE", code
        assert not is_compulsory_for(c[code], "BTECH_CHE")
    for code, slot in (("MTH113", "IC"), ("ETH111", "IC"), ("ESO204", "ESO"), ("ELC111", "SCHEME")):
        assert effective_course_type(c[code], "BTECH_CHE") == slot
        assert is_compulsory_for(c[code], "BTECH_CHE")


def test_a_slot_the_template_does_not_fill_keeps_its_pool():
    """CSE's ESO slot (22 credits) is only half templated: the other ESO courses stay ESO for a CSE student."""
    s = _structure()
    closed = close_filled_fixed_slots(s)
    c = {x.code: x for x in s.courses}
    assert "ESO" not in closed["BTECH_CSE"]
    assert effective_course_type(c["HSO201"], "BTECH_CSE") == "ESO"
    assert effective_course_type(c["ESO204"], "BTECH_CSE") == "ESO"
    # CSE's IC (6 credits) is filled by MTH113: another programme's core is an outside course there too
    assert effective_course_type(c["PHY115"], "BTECH_CSE") == "OE"


def test_hss_is_an_institute_pool_and_never_closed():
    s = _structure()
    close_filled_fixed_slots(s)
    eng = next(x for x in s.courses if x.code == "ENG404")
    assert effective_course_type(eng, "BTECH_CHE") == "HSS"


def test_marking_is_idempotent_and_leaves_non_branch_relative_courses_alone():
    s = _structure()
    s.courses.append(Course.model_validate({"code": "OLD101", "title": "x", "credits": 4, "type": "IC"}))
    close_filled_fixed_slots(s)
    first = {x.code: list((x.model_extra or {}).get("closed_for") or []) for x in s.courses}
    close_filled_fixed_slots(s)
    assert first == {x.code: list((x.model_extra or {}).get("closed_for") or []) for x in s.courses}
    old = next(x for x in s.courses if x.code == "OLD101")
    assert effective_course_type(old, "BTECH_CHE") == "IC"
