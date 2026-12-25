"""Knowledge answers through knowledge.answer (agent_gateway/knowledge_tools.py), the tool the chat agent's knowledge
skill calls, against the seeded Postgres views. Offline. Ported from the retrieval assertions of the old chat tests
(build plan R2, R3, RC); the conversation parts (ordinals, ellipsis, wording) are the chat agent's now."""
from __future__ import annotations

import re
import shutil

import psycopg
import pytest

from agent_gateway.knowledge_tools import KnowledgeBridge, RetrievalKB
from orchestrator.retrieval.db import KBReader
from orchestrator.retrieval.service import Retrieval
from recommendation_system.src.service import RecommendationService

from .conftest import ROOT, SID


@pytest.fixture
def ask(tmp_path, kb_db_url):
    rec_dir = tmp_path / "rec"
    shutil.copytree(ROOT / "recommendation_system" / "data", rec_dir)
    shutil.copytree(ROOT / "data" / "student_state" / "samples" / "recommendation", rec_dir / "students")
    bridge = KnowledgeBridge(RecommendationService(str(rec_dir)))
    bridge._retrieval = Retrieval(KBReader(kb_db_url), kb=RetrievalKB())

    def go(question: str, **kw):
        out = bridge.answer({"student_id": SID, "question": question, **kw})
        out["text"] = "\n".join([out["lead"] or "", *(f["text"] for f in out["facts"]), out["empty_text"] or ""])
        return out
    yield go
    bridge._retrieval.reader.close()


def test_course_offering_answer_is_a_cited_fact(ask):
    out = ask("Is CHE326 offered in the odd semester?", ask_type="WHEN")
    assert "both semesters" in out["text"] and "CHE326" in out["text"]
    assert any(f["ref"] == "course:CHE326" and f["source"] for f in out["facts"])


def test_a_wrong_premise_is_corrected(ask, kb_db_url):
    with psycopg.connect(kb_db_url) as c:
        row = c.execute("SELECT o.code FROM kb.offering o JOIN kb.catalogue_course k ON k.code = o.code "
                        "WHERE o.invalid_at IS NULL AND o.code ~ '^CHE[0-9]{3}$' GROUP BY o.code "
                        "HAVING bool_and(o.parity = 'ODD') ORDER BY o.code LIMIT 1").fetchone()
    assert row, "no odd-only course in the seeded offerings"
    out = ask(f"Is {row[0]} offered in even sem?", ask_type="WHEN", subjects=[row[0]], parity="EVEN")
    assert out["text"].lstrip().startswith("No") and "odd semester" in out["text"], out["text"]


def test_prerequisites_are_checked_against_the_record(ask):
    out = ask("what do I need before taking CHE326?", ask_type="ELIGIBILITY")
    assert "MTH102" in out["text"] and "can take it" in out["text"]


def test_rules_come_from_the_rulebook_with_the_students_limit(ask):
    assert "your limit is 65 credits" in ask("what's the maximum credits I can take in a semester?", ask_type="RULE", rule_topic="max_credits")["text"]


def test_a_question_the_kb_cannot_answer_is_said_plainly(ask):
    out = ask("what is the minimum attendance requirement?", ask_type="RULE")
    assert not out["facts"] and "don't have a rule about that" in out["text"]
    assert not re.search(r"\d", out["text"])  # nothing made up


def test_which_courses_teach_a_skill_lists_them(ask, needs_partition):
    needs_partition("course_workbooks")
    out = ask("which courses teach sql?", ask_type="WHO_TEACHES")
    assert out["ask_type"] == "WHO_TEACHES" and any("CS315" in f["text"] for f in out["facts"])


def test_concept_questions_point_to_where_it_is_taught_without_teaching(ask):
    out = ask("explain heat transfer to me", ask_type="WHERE_TAUGHT", subjects=["heat transfer"], explain=True)
    assert "CHE212" in out["text"] and "conduction is" not in out["text"].lower()


def test_competitive_exam_dates_are_never_invented(ask, kb_db_url):
    with psycopg.connect(kb_db_url) as c:
        rows = c.execute("SELECT source_url FROM kb.competitive_exam WHERE invalid_at IS NULL AND exam_id ILIKE "
                         "'gate%%' AND (exam_date IS NOT NULL OR registration_open IS NOT NULL)").fetchall()
    text = ask("when is GATE registration?", ask_type="DEADLINE", subjects=["GATE"])["text"]
    dated = re.search(r"\b\d{1,2} (jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", text.lower())
    if not rows:
        assert "don't have confirmed dates" in text and not dated
    else:
        assert dated and any(u and u in text for (u,) in rows), text


def test_same_question_same_facts(ask):
    assert [f["ref"] for f in ask("which courses teach sql?", ask_type="WHO_TEACHES")["facts"]] == \
        [f["ref"] for f in ask("which courses teach sql?", ask_type="WHO_TEACHES")["facts"]]


def test_an_ambiguous_name_comes_back_as_options(ask):
    out = ask("can I take fluid mechanics?", ask_type="ELIGIBILITY", subjects=["fluid mechanics"])
    assert out.get("ambiguous") and len(out["ambiguous"]["options"]) >= 2


def test_interests_from_memory_give_career_suggestions_with_reasons(ask, needs_partition):
    needs_partition("careers")
    out = ask("what careers would suit me?", ask_type="EXPLORE", interests=["chess", "ran sponsorships for the fest"])
    assert "worth exploring" in out["text"] and out["text"].count("because of") >= 3
    assert "you should be" not in out["text"].lower()


def test_a_valid_reference_is_used_and_an_invented_one_is_not(kb_reader):
    from orchestrator.retrieval.models import StudentContext
    r = Retrieval(kb_reader)
    ctx = StudentContext(student_id=SID, dept="CHE")
    ok = r.answer(ctx, "how many credits does it have?", ask_type="DESCRIBE",
                  mentions=[{"text": "it", "ref": "course:CHE326", "confidence": "HIGH"}])
    assert ok.cards and ok.cards[0].entity_ref == "course:CHE326"
    bad = r.answer(ctx, "how many credits does it have?", ask_type="DESCRIBE",
                   mentions=[{"text": "it", "ref": "course:XYZ999", "confidence": "HIGH"}])
    assert not any(c.entity_ref == "course:XYZ999" for c in bad.cards)


