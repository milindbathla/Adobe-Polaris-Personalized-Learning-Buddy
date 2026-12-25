"""A topic quiz's topic and its direct prerequisites with the student's mastery (skill_set.quiz_topic, D132)."""
from types import SimpleNamespace

import pytest

from recommendation_system.src.models import Mastery, SkillMastery, TopicMastery
from recommendation_system.src.skill_set import quiz_topic


def _topic(tid, course, skill, prereqs=()):
    return SimpleNamespace(id=tid, title=tid.title(), course_code=course, prereq_topics=list(prereqs),
                           teaches=[SimpleNamespace(skill_id=skill, weight=1.0, target_level=2.0)])


GRAPH = SimpleNamespace(
    rules=SimpleNamespace(mastery_threshold=0.85),
    topics={"rings": _topic("rings", "MTH204", "sk_alg", ["binops", "groups", "wb"]),
            "binops": _topic("binops", "MTH204", "sk_alg"),
            "groups": _topic("groups", "MTH204", "sk_grp"),
            "wb": _topic("wb", None, "nc_x"),                       # a workbook topic: never offered
            "plain": _topic("plain", "MTH204", "sk_alg")})


def test_first_unmastered_prerequisite_in_stored_order():
    m = Mastery(student_id="S", topics={"binops": TopicMastery(p_mastery=0.9)})   # binops is mastered
    r = quiz_topic(GRAPH, m, "rings")
    assert [(p["topic_id"], p["mastered"]) for p in r["prereqs"]] == [("binops", True), ("groups", False),
                                                                     ("wb", False)]
    assert r["first_unmastered"]["topic_id"] == "groups"


def test_every_prerequisite_mastered_means_none_to_offer():
    m = Mastery(student_id="S", topics={"binops": TopicMastery(p_mastery=0.9)},
                skills={"sk_grp": SkillMastery(p_mastery=0.5)})            # at the topic's level: mastered
    assert quiz_topic(GRAPH, m, "rings")["first_unmastered"] is None


def test_a_topic_with_no_prerequisites_and_the_errors():
    assert quiz_topic(GRAPH, Mastery(student_id="S"), "plain")["first_unmastered"] is None
    with pytest.raises(KeyError):
        quiz_topic(GRAPH, Mastery(student_id="S"), "nope")
    with pytest.raises(ValueError):
        quiz_topic(GRAPH, Mastery(student_id="S"), "wb")


def test_the_other_topics_of_the_course_come_with_it():
    r = quiz_topic(GRAPH, Mastery(student_id="S"), "rings")
    assert {t["topic_id"] for t in r["course_topics"]} == {"binops", "groups", "plain"}   # same course, not itself


# ---------------------------------------------------------------- finding a course topic from typed words
from recommendation_system.src.skill_set import find_course_topics  # noqa: E402

SEARCH = SimpleNamespace(
    courses={"CHE213": SimpleNamespace(title="Fluid Mechanics"), "CE341": SimpleNamespace(title="Hydraulics")},
    topics={"t_pipe": SimpleNamespace(title="Pipe Flow and Friction", course_code="CHE213",
                                      teaches=[SimpleNamespace(skill_id="sk_fluid")]),
            "t_pipe_ce": SimpleNamespace(title="Pipe Flow Networks", course_code="CE341",
                                         teaches=[SimpleNamespace(skill_id="sk_hyd")]),
            "t_bern": SimpleNamespace(title="Bernoulli Equation", course_code="CHE213",
                                      teaches=[SimpleNamespace(skill_id="sk_fluid")]),
            "wb_pipe": SimpleNamespace(title="Pipe flow for interviews", course_code=None, teaches=[])})


def test_course_topics_only_and_the_students_courses_first():
    hits = find_course_topics(SEARCH, "quiz me on pipe flow", ["CHE213"])
    assert [h["topic_id"] for h in hits] == ["t_pipe", "t_pipe_ce"]       # no workbook topic; own course first
    assert hits[0]["own_course"] and not hits[1]["own_course"]
    assert find_course_topics(SEARCH, "bernoulli", [])[0]["topic_id"] == "t_bern"
    assert find_course_topics(SEARCH, "quiz me", []) == []                 # no topic words: nothing


def test_a_course_code_in_the_words_limits_the_search_to_that_course():
    """Asked for a topic "(CHE213)", a same-named topic of another course must not be picked."""
    for words, course in (("pipe flow (CE341)", "CE341"), ("CHE213 pipe flow", "CHE213")):
        hits = find_course_topics(SEARCH, words, ["CHE213"])
        assert hits and {h["course_code"] for h in hits} == {course}


def test_words_that_are_a_course_title_mean_that_course():
    """"classical dynamics" offered neuroscience: one shared word in a topic title beat the course of that name."""
    graph = SimpleNamespace(
        courses={"PHY112": SimpleNamespace(title="Classical Dynamics"), "CGS641": SimpleNamespace(title="Neuroscience")},
        topics={"n": SimpleNamespace(title="Neural system dynamics", course_code="CGS641", teaches=[]),
                "p1": SimpleNamespace(title="Rigid bodies", course_code="PHY112", teaches=[]),
                "p2": SimpleNamespace(title="Phase space", course_code="PHY112", teaches=[])})
    hits = find_course_topics(graph, "quiz me on classical dynamics", ["CGS641"])
    assert [h["topic_id"] for h in hits[:2]] == ["p1", "p2"] and hits[0]["score"] * 0.85 > hits[2]["score"]
