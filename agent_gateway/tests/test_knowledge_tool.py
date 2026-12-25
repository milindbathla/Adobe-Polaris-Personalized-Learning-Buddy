"""knowledge.answer: the gateway tool the chat agent's knowledge skill uses to reach the knowledge search."""
from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from agent_gateway.knowledge_tools import ASK_TYPES, KnowledgeBridge, RetrievalKB, register_knowledge
from agent_gateway.registry import ToolError, ToolRegistry
from orchestrator.retrieval.models import FactCard, Personal, RetrievalResult


def _student():
    profile = NS(programme_id="BTECH_CHE", cpi=7.8, current_term="2027-EVEN",
                 completed_courses=[NS(code="CHE211")], current_courses=["CS201"], backlogs=[],
                 pinned_courses=[{"code": "CHE657", "term": "2028-ODD"}], remaining_slot_credits={"DE": 18})
    plan = NS(semester_plan=NS(terms=[NS(term="2027-ODD", courses=[NS(code="CHE331")])]))
    return NS(profile=profile, plans=NS(current=lambda: plan),
              mastery=NS(model_dump=lambda: {"skills": {"S022": {"p_mastery": 0.3}}}),
              goals=NS(current=lambda: [NS(profile_ref="g_sde")]))


class FakeRetrieval:
    def __init__(self):
        self.calls = []

    def answer(self, ctx, question, **kw):
        self.calls.append((ctx, question, kw))
        return RetrievalResult(plan_id="who_teaches", ask_type="WHO_TEACHES", lead="2 courses teach ML:",
                               cards=[FactCard(fact_id="kb:teaches:CHE657:skill:S022", entity_ref="course:CHE657",
                                               entity_type="course", text="CHE657 Machine Learning in ChE.",
                                               source={"source_type": "catalogue"},
                                               personal=Personal(eligible=False, missing_prereqs=["CHE655A"]))])


def _bridge(retrieval, error=None):
    b = KnowledgeBridge(NS(_student=lambda sid: _student()))
    b._retrieval, b._error = retrieval, error  # the KB and database are not needed here
    return b


def test_answer_builds_the_student_context_and_returns_facts():
    r = FakeRetrieval()
    out = _bridge(r).answer({"student_id": "S1024", "question": "machine learning courses",
                             "subjects": ["machine learning"], "now": "2026-12-05T10:00:00+05:30"})
    ctx, q, kw = r.calls[0]
    assert q == "machine learning courses" and kw["subject_texts"] == ["machine learning"]
    assert ctx.dept == "CHE" and ctx.completed == ["CHE211"] and ctx.current == ["CS201"]
    assert ctx.plan_terms == {"CHE331": "2027-ODD"} and ctx.pins == {"CHE657": "2028-ODD"}
    assert ctx.mastery == {"S022": 0.3} and ctx.goal_refs == ["g_sde"]
    assert out["lead"] == "2 courses teach ML:" and out["ask_type"] == "WHO_TEACHES"
    f = out["facts"][0]
    assert f["text"].startswith("CHE657") and f["ref"] == "course:CHE657" and f["source"] == "catalogue"
    assert f["personal"]["missing_prereqs"] == ["CHE655A"] and "ambiguous" not in out


def test_retrieval_off_is_an_error_not_an_empty_answer():
    with pytest.raises(ToolError) as e:
        _bridge(None, error="OperationalError: no database").answer({"student_id": "S1024", "question": "x"})
    assert e.value.code == "RETRIEVAL_UNAVAILABLE"


def test_bad_arguments_are_refused_before_any_lookup():
    r = FakeRetrieval()
    b = _bridge(r)
    for bad in ({"student_id": "S1024", "question": "  "},
                {"student_id": "S1024", "question": "x", "ask_type": "NOPE"}):
        with pytest.raises(ToolError) as e:
            b.answer(bad)
        assert e.value.code == "INVALID_ARGUMENTS"
    assert r.calls == []


def test_the_tool_is_read_only_and_takes_the_server_set_fields(monkeypatch):
    monkeypatch.setenv("AGENT_KNOWLEDGE_WARM", "0")
    reg = ToolRegistry(None)
    register_knowledge(reg, recommendation=None)
    t = reg.tools["knowledge.answer"]
    assert t.mutates is False and t.tags == ["knowledge"]  # no card: it writes nothing
    props = t.parameters["properties"]
    assert {"student_id", "now"} <= set(props) and props["ask_type"]["enum"] == ASK_TYPES


def test_ambiguity_options_carry_their_refs_for_the_agents_next_call():
    from orchestrator.retrieval.models import Candidate, Resolution

    class Ambiguous(FakeRetrieval):
        def answer(self, ctx, question, **kw):
            res = super().answer(ctx, question, **kw)
            res.ambiguous = Resolution(text="fluid mechanics", decision="AMBIGUOUS", candidates=[
                Candidate(entity_ref=f"course:{c}", entity_type="course", label=c, score=0.9, method="fuzzy",
                          detail={}) for c in ("ME231", "CHE211")])
            return res
    out = _bridge(Ambiguous()).answer({"student_id": "S1024", "question": "can I take fluid mechanics?"})
    assert [o["label"] for o in out["ambiguous"]["options"]] == ["ME231", "CHE211"]
    assert [o["ref"] for o in out["ambiguous"]["options"]] == ["course:ME231", "course:CHE211"]


def test_an_answer_says_whether_the_database_backed_it():
    out = _bridge(FakeRetrieval()).answer({"student_id": "S1024", "question": "machine learning courses"})
    assert out["backed"] is True and out["general_ok"] is False


@pytest.mark.parametrize("reason,text,backed", [
    ("NOT_IN_KB", "I couldn't find CHE999 in my data.", False),
    ("NOT_INGESTED_YET", "That part of the catalogue isn't loaded yet.", False),
    ("NO_MATCH", "What do you enjoy doing, in or outside class?", True),  # asks the student, not missing data
    ("OUT_OF_SCOPE", None, True),                                         # not a knowledge question at all
])
def test_only_missing_data_counts_as_not_backed(reason, text, backed):
    class Empty(FakeRetrieval):
        def answer(self, ctx, question, **kw):
            return RetrievalResult(plan_id="x", ask_type="DESCRIBE", empty_reason=reason, empty_text=text)
    assert _bridge(Empty()).answer({"student_id": "S1024", "question": "q"})["backed"] is backed


# ---------------------------------------------------------------- electives (D137)
from agent_gateway.knowledge_tools import elective_topic  # noqa: E402


def test_elective_topic_comes_from_the_models_subjects():
    assert elective_topic([]) is None
    assert elective_topic(["machine learning"]) == "machine learning"
    assert elective_topic(["finance", " quant "]) == "finance | quant"


def _elective_result(topic=None):
    course = {"code": "CHE657", "title": "Machine Learning in Chemical Engineering", "slot": "DE", "credits": 9,
              "offered_in": ["ODD"], "eligible": False, "missing_prereqs": ["CHE301"], "in_plan_term": None,
              "builds": ["Machine learning"], "teaches": ["Machine learning"], "title_match": True, "fit": 1.0}
    oe = dict(course, code="CS771", title="Introduction to Machine Learning", slot="OE", eligible=True,
              missing_prereqs=[], in_plan_term="2027-ODD")
    return {"student_id": "S1", "programme_id": "BTECH_CHE", "topic": topic, "goal_skills_open": 3,
            "groups": {"DE": {"credits_left": 27, "total_matches": 1, "courses": [course]},
                       "OE": {"credits_left": 54, "total_matches": 4, "courses": [oe]}}}


def test_elective_questions_are_answered_by_the_recommender():
    calls = []

    def opts(sid, slot=None, topic=None, limit=6, now=None):
        calls.append((sid, slot, topic))
        return _elective_result(topic)

    b = KnowledgeBridge(NS(_student=lambda sid: _student(), elective_options=opts))
    out = b.answer({"student_id": "S1", "question": "good ML department and open electives for my goal",
                    "ask_type": "ELECTIVES", "subjects": ["ml"]})
    assert calls == [("S1", None, "ml")]  # the service expands ml
    assert out["ask_type"] == "ELECTIVES" and out["backed"] is True and out["truncated"] is True
    de, oe = out["facts"]
    assert "CHE657" in de["text"] and "department elective (DE)" in de["text"] and "27" in de["text"]
    assert "prerequisites still missing: CHE301" in de["text"] and de["flags"] == ["NOT_ELIGIBLE"]
    assert "open elective (OE)" in oe["text"] and "you can take it now" in oe["text"] and "2027-ODD" in oe["text"]


def test_an_elective_question_that_names_a_course_goes_to_retrieval():
    b = KnowledgeBridge(NS(_student=lambda sid: _student(),
                           elective_options=lambda *a, **k: pytest.fail("not an elective listing")))
    b._error = "no retrieval in this test"
    with pytest.raises(Exception):
        b.answer({"student_id": "S1", "question": "is CHE657 an open elective?", "ask_type": "ELECTIVES",
                  "courses": ["CHE657"]})


def test_named_course_gets_its_slot_for_this_student():
    """"Is CHE657 a department elective for me?": the retrieval has no DE/OE, the recommender says which slot."""
    seen = []

    def slots(sid, codes):
        seen.append(codes)
        return {"courses": {"CHE657": {"code": "CHE657", "title": "Machine Learning in ChE", "dept": "CHE",
                                       "slot": "DE", "credits": 9}}}

    b = KnowledgeBridge(NS(_student=lambda sid: _student(), course_slots=slots))
    b._retrieval = FakeRetrieval()
    out = b.answer({"student_id": "S1", "question": "is CHE657 a department elective for me?", "ask_type": "SLOT",
                    "courses": ["CHE657"]})
    assert seen == [["CHE657"]] and out["backed"] is True
    assert out["facts"][0]["text"] == "For you, CHE657 Machine Learning in ChE (CHE) counts as a department elective (DE)."
    plain = KnowledgeBridge(NS(_student=lambda sid: _student(), course_slots=lambda *a: pytest.fail("no slot ask")))
    plain._retrieval = FakeRetrieval()
    plain.answer({"student_id": "S1", "question": "what does CHE657 teach?"})


def test_the_model_decides_whether_a_general_answer_is_allowed():
    class Empty(FakeRetrieval):
        def answer(self, ctx, question, **kw):
            return RetrievalResult(plan_id="x", ask_type="DESCRIBE", empty_reason="NOT_IN_KB")
    b = _bridge(Empty())
    assert b.answer({"student_id": "S1024", "question": "what is entropy?", "general": True})["general_ok"] is True
    assert b.answer({"student_id": "S1024", "question": "what is CHE999?"})["general_ok"] is False
