"""A student past semester 1 who gives no gradesheet and no ledger: the template's earlier semesters are assumed
passed (self-declared), the current one registered, so the first plan can meet the credit rules."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from onboarding.commit import build_records
from recommendation_system.src.storage import JSONStore

KB = JSONStore(Path(__file__).resolve().parents[2] / "data" / "kb" / "engine" / "che_bt").load_kb()
NOW = datetime(2027, 7, 26, tzinfo=timezone.utc)


def _state(year: int, term: str, courses=None):
    return {"profile": {"programme_id": KB.structure.programme.id, "current_year": year, "current_term": term},
            "ledger": {"courses": courses or [], "source": "manual"}, "goal": {}}


def _records(state):
    from onboarding.config import thresholds
    return build_records("S9999", state, {}, thresholds(), NOW, {}, kb=KB)


def _template(sem):
    return [c.code for c in KB.structure.courses if (c.model_extra or {}).get("template_semester") == sem]


def test_second_year_without_ledger_assumes_year_one_passed():
    out = _records(_state(2, "2027-ODD"))
    prof = out["profile"]
    done = {c.code for c in prof.completed_courses}
    assert done == set(_template(1) + _template(2))
    assert all(c.model_extra.get("evidence_strength") == "self_declared" for c in prof.completed_courses)
    assert set(prof.current_courses) == set(_template(3))
    assert any("assumed the template" in n for n in out["notes"])


def test_first_semester_assumes_nothing_and_a_typed_ledger_is_kept_and_filled_around():
    assert not _records(_state(1, "2026-ODD"))["profile"].completed_courses
    out = _records(_state(2, "2027-ODD", [{"code": "CHE211", "status": "completed", "grade": "B", "term": "2027-EVEN",
                                           "typed": True}]))
    done = [c.code for c in out["profile"].completed_courses]
    assert done[0] == "CHE211" and done.count("CHE211") == 1        # the typed row first, never duplicated
    assert set(_template(1) + _template(2)) <= set(done)             # the rest of year 1 filled from the template
    assert any("assumed the template" in n for n in out["notes"])


def test_a_partial_typed_ledger_is_filled_around_and_baskets_count():
    st = _state(3, "2027-ODD", [{"code": "CHE201", "status": "completed", "grade": "B", "term": "2026-ODD",
                                 "typed": True}])
    st["ledger"]["basket_picks"] = {
        "basket:HSS:3:0": {"type": "HSS", "semester": 3, "code": "ECO111"},     # named
        "basket:DE:4:0": {"type": "DE", "semester": 4, "code": None}}           # "not sure"
    out = _records(st)
    prof = out["profile"]
    done = {c.code for c in prof.completed_courses}
    earlier = set(_template(1) + _template(2) + _template(3) + _template(4))
    assert earlier <= done | {"CHE201"} and "ECO111" in done
    assert sum(c.code == "CHE201" for c in prof.completed_courses) == 1        # typed row not duplicated
    hss = next(s.credits for s in KB.structure.programme.slots if s.type == "HSS")
    assert prof.remaining_slot_credits["HSS"] < hss                             # ECO111 counted
    assert any("not given" in n for n in out["notes"])                         # the unknown DE slot


def test_a_gradesheet_is_the_record_and_is_not_filled():
    st = _state(3, "2027-ODD", [{"code": "CHE201", "status": "completed", "grade": "B", "term": "2026-ODD"}])
    st["ledger"]["source"] = "gradesheet"
    assert {c.code for c in _records(st)["profile"].completed_courses} == {"CHE201"}


def test_re_onboarding_without_a_ledger_keeps_the_stored_courses_and_cpi():
    first = _records(_state(2, "2026-ODD"))["profile"].model_copy(update={"cpi": 8.4})
    from onboarding.config import thresholds
    again = build_records("S9999", _state(2, "2026-ODD"), {}, thresholds(), NOW, {"profile": first}, kb=KB)["profile"]
    assert first.completed_courses
    assert again.completed_courses == first.completed_courses
    assert again.current_courses == first.current_courses and again.backlogs == first.backlogs
    assert again.cpi == 8.4
