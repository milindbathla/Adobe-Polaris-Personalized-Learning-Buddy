"""The quiz scope comes from the recommender, which loads the student, which asks this engine for signals and so for
the quiz scope again. The nested question must fall back instead of calling the recommender again."""
from assessment_agent.service import AssessmentService


def test_quiz_scope_does_not_reenter_the_recommender():
    service = AssessmentService.__new__(AssessmentService)  # only the skill source is used: no database, no model
    calls, nested = [], []

    def source(student_id):
        calls.append(student_id)
        nested.append(service._quiz_skills(student_id))
        return ["skill.a"]

    service.skill_source = source

    assert service._quiz_skills("S1") == ["skill.a"]
    assert calls == ["S1"]
    assert nested == [None]
    assert service._quiz_skills("S1") == ["skill.a"]  # the guard is released after each call
