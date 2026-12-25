"""Minor eligibility and progress (C1): the window from UG manual 10.4.2, the credit range, and groups."""
from recommendation_system.src.minors import current_semester, minor_status
from recommendation_system.src.models import CompletedCourse, Minor, MinorGroup, Profile

# a synthetic minor template (no institute data): one compulsory slot with an alternative, then two of three
MINOR = Minor(id="m_test", name="Test Minor", dept="XYZ", min_credits=27, max_credits=36, groups=[
    MinorGroup(kind="compulsory", slots=[["X101A", "Y101"]]),
    MinorGroup(kind="choose_n", n_required=2, slots=[["X201"], ["X301"], ["X401"]])])
CREDITS = {"X101": 9, "Y101": 9, "X201": 9, "X301": 9, "X401": 9}


def _prof(year: int, term: str, done=()):
    return Profile(student_id="S9", programme_id="BTECH_CHE", current_year=year, current_term=term, cpi=0.0,
                   completed_courses=[CompletedCourse(code=c, grade="B", term="") for c in done])


def test_semester_and_window():
    assert current_semester(_prof(2, "2027-ODD")) == 3
    assert minor_status(MINOR, _prof(2, "2027-ODD"), CREDITS)["apply_window"] == "ahead"
    assert minor_status(MINOR, _prof(2, "2028-EVEN"), CREDITS)["apply_window"] == "open"
    assert minor_status(MINOR, _prof(4, "2030-EVEN"), CREDITS)["apply_window"] == "passed"


def test_groups_alternatives_and_credits():
    st = minor_status(MINOR, _prof(3, "2028-ODD", ["X201"]), CREDITS, planned={"X301"})
    assert (st["credits_done"], st["credits_planned"]) == (9, 9)
    assert st["missing"] == ["X101A or Y101"] and not st["on_track"]
    st = minor_status(MINOR, _prof(3, "2028-ODD", ["X201", "Y101"]), CREDITS, planned={"X301"})
    assert st["on_track"] and not st["missing"]
