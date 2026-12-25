"""D115: goals merged into another goal stay findable by name in kb.entity_search."""
from __future__ import annotations

from backend.app.ingest import search_index as SI


class _Rows(list):
    def fetchall(self):
        return list(self)


class _Conn:
    """Answers _entries' queries: goals as given, every other view empty."""
    def __init__(self, goals):
        self.goals = goals

    def execute(self, sql, *a):
        return _Rows(self.goals if "FROM kb.v_goal" in sql else [])


def _goal(gid, name, merged=None):
    return {"goal_id": gid, "name": name, "goal_list": "workbook", "family": None, "merged_into": merged}


def test_merged_goals_alias_their_target_or_are_indexed_when_the_target_is_no_goal():
    rows = SI._entries(_Conn([
        _goal("g_software_sde", "Software Engineer (SDE)"),
        _goal("t1:G01", "Software Engineering and Application Development", merged="g_software_sde"),
        _goal("competitive:01", "UPSC Civil Services and Central Government Exams", merged="survey:upsc"),
    ]))
    by_ref = {r["entity_ref"]: r for r in rows}
    assert "goal:t1:G01" not in by_ref  # a duplicate of an indexed goal is not a second entry ...
    assert "software engineering and application development" in by_ref["goal:g_software_sde"]["aliases"]  # ... its name finds the goal
    upsc = by_ref["goal:competitive:01"]  # merged into a survey code, which has no entry: indexed as itself
    assert upsc["detail"]["merged_into"] == "survey:upsc"
    assert "upsc civil services and central government exams" in upsc["aliases"]
