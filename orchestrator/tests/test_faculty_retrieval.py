"""Tests for additive faculty research-area retrieval (migration 0038, FACULTY plan)."""
from __future__ import annotations

from typing import Any

from agent_gateway.knowledge_tools import ASK_TYPES
from orchestrator.retrieval.faculty import find_department, search_faculty
from orchestrator.retrieval.service import _load_plans


class _FakeReader:
    def __init__(self) -> None:
        self.units = [
            {"unit_code": "CSE", "name": "Computer Science & Engineering", "grouping": "Engineering", "research_areas": []},
            {"unit_code": "EE", "name": "Electrical Engineering", "grouping": "Engineering", "research_areas": []},
            {"unit_code": "ME", "name": "Mechanical Engineering", "grouping": "Engineering", "research_areas": []},
        ]

    def rows(self, sql: str, params: Any = (), *, cap: Any = None) -> tuple[list[dict[str, Any]], bool]:
        if "to_regclass" in sql:
            return ([{"has_vf": True, "has_fi": True, "has_au": True}], False)
        if "FROM kb.academic_unit" in sql and "ORDER BY unit_code" in sql:
            return (self.units, False)
        if "FROM kb.academic_unit" in sql:
            return ([u for u in self.units if u["unit_code"] == params[0]], False)
        if "count(*)::int AS n FROM kb.v_faculty" in sql:
            return ([{"n": 1}], False)
        if "GROUP BY fi.label" in sql:
            return ([{"label": "Applied Cryptography", "theme": "Computing & AI", "faculty_count": 2}], False)
        if "ORDER BY f.faculty_id LIMIT" in sql:
            return ([{
                "faculty_id": "fac_0200", "name": "prof_0200", "unit_code": "CSE", "also_listed": [],
                "title": "Assistant Professor", "appointment": "regular_joint", "contact_guidance": "shortlist",
                "research_evidence": "published", "research_topics": ["Applied Cryptography"],
                "research_text": "Applied Cryptography", "source_type": "institute",
                "source_url": None, "ingest_run_id": 19, "as_of_semester": None,
            }], False)
        if "lex_score" in sql:
            return ([{
                "faculty_id": "fac_0200", "name": "prof_0200", "unit_code": "CSE", "also_listed": [],
                "title": "Assistant Professor", "appointment": "regular_joint", "contact_guidance": "shortlist",
                "research_evidence": "published", "research_topics": ["Applied Cryptography"],
                "research_text": "Applied Cryptography", "source_type": "institute",
                "source_url": None, "ingest_run_id": 19, "as_of_semester": None,
                "lex_score": 0.95, "matched_interests": ["Applied Cryptography"],
            }], False)
        return ([], False)

    def bulk(self, sql: str, params: Any = (), *, timeout_ms: int = 30000) -> list[dict[str, Any]]:
        return []


def test_faculty_asktype_and_plan():
    plans = _load_plans()
    assert plans["FACULTY"]["tools"] == {"none": ["faculty_search"]}
    assert "FACULTY" in ASK_TYPES


def test_find_department_takes_the_models_argument_only():
    r = _FakeReader()
    assert find_department(r, "CSE") == "CSE"
    assert find_department(r, "computer science & engineering") == "CSE"
    assert find_department(r, "me") == "ME"
    assert find_department(r, "professors") is None   # no word guessing from free text
    assert find_department(r, None) is None


def test_search_faculty_modes():
    r = _FakeReader()
    dept = search_faculty(r, "", dept="CSE")
    assert dept["status"] == "ok"
    assert dept["mode"] == "department_summary"
    assert dept["dept"] == "CSE"

    topic = search_faculty(r, "cryptography", dept="CSE")
    assert topic["status"] == "ok"
    assert topic["mode"] == "topic_search"
    assert topic["faculty"][0]["name"] == "prof_0200"
