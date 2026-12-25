"""The assessment engine's default scope is the recommender's quiz scope (D130), in its order."""
import pytest

from assessment_agent import catalog as CAT
from assessment_agent.blueprint import build_blueprint, skill_priorities
from assessment_agent.profile import StudentProfile, attach_priors
from assessment_agent.service import AssessmentService


@pytest.fixture(autouse=True)
def small_catalogue():
    prev = CAT._CURRENT
    CAT.install(CAT.Catalog.from_spec(
        {"sk_goal": "Goal skill", "sk_course": "Course skill", "sk_pre": "Prerequisite"},
        goals={"g1": {"sk_goal": 3}}, course_skills={"C1": ["sk_course"]}))
    yield
    CAT._CURRENT = prev  # the process catalogue other tests installed (or none)


def _profile(quiz_scope):
    p = StudentProfile("S", goals=["g1"], current_courses=["C1"], quiz_scope=quiz_scope,
                       # the goal skill is the weakest, so the gap alone would put it first
                       mastery={"sk_pre": {"level_estimate": 3.0}, "sk_course": {"level_estimate": 3.0}})
    attach_priors(p)
    return p


def test_scope_and_order_follow_the_quiz_scope():
    p = _profile({"sk_pre": 0, "sk_course": 1, "sk_goal": 2})
    assert p.scope == ["sk_pre", "sk_course", "sk_goal"]
    assert [s for s, _, _ in skill_priorities(p)] == ["sk_pre", "sk_course", "sk_goal"]
    assert [c.skill for c in build_blueprint(p, "practice")][:1] == ["sk_pre"]


def test_no_quiz_scope_falls_back_to_goal_requirements():
    p = _profile({})
    assert p.scope[0] == "sk_goal"
    assert skill_priorities(p)[0][0] == "sk_goal"


def test_a_failing_source_means_the_fallback_not_an_error():
    svc = AssessmentService.__new__(AssessmentService)  # only the hook is exercised
    svc.skill_source = None
    assert svc._quiz_skills("S") is None
    svc.skill_source = lambda sid: ["sk_pre", "sk_goal"]
    assert svc._quiz_skills("S") == ["sk_pre", "sk_goal"]

    def broken(sid):
        raise RuntimeError("recommender down")
    svc.skill_source = broken
    assert svc._quiz_skills("S") is None
