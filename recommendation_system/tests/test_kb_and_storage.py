"""Phase 1: JSON loader, in-memory graph, atomic writer (UT-01)."""
import json
import os

import pytest

from recommendation_system.src.graph import GraphIntegrityError, JSONGraphLoader, eval_expr
from recommendation_system.src.models import Course
from recommendation_system.src.storage import atomic_write_json


def test_kb_json_loading_integrity(store):
    """UT-01: builds the prerequisite DAG and the competency indexes."""
    g = JSONGraphLoader().load(store.load_kb())
    assert g.problems == []
    assert g.prereq_adj["CHE311"] == {"CHE213", "CHE211"}
    assert "CHE311" in g.dependents["CHE213"]
    assert g.primary_skill("CHE213") == "sk_fluid_mech"
    assert {t for t, _ in g.topics_by_skill["sk_dsa"]} >= {"t_binary_trees", "t_arrays"}
    assert ("res_nptel_dsa", 3) in g.resources_by_topic["t_binary_trees"]
    assert "itm_binary_tree_bfs" in g.practice_by_topic["t_binary_trees"]


def test_kb_flags_missing_prerequisite_reference(store):
    """UT-01: a dangling prerequisite is a pending reference, not an integrity failure (D78, CLAUDE.md 9.1); a
    dangling anti-requisite is still a hard error (strict mode raises)."""
    kb = store.load_kb()
    kb.structure.courses.append(Course(code="CHE501", title="Ghost", credits=3, type="DE",
                                       prereq_expr={"AND": ["CHE999"]}))
    g = JSONGraphLoader().load(kb)
    assert "course CHE501: missing prerequisite reference CHE999" in g.pending_references
    assert "CHE999" not in g.prereq_adj["CHE501"]  # the solver assumes every prerequisite in the graph exists
    kb.structure.courses.append(Course(code="CHE502", title="Ghost 2", credits=3, type="DE", anti_req=["CHE998"]))
    with pytest.raises(GraphIntegrityError) as exc:
        JSONGraphLoader().load(kb)
    assert any("missing anti-requisite reference CHE998" in p for p in exc.value.problems)
    lenient = JSONGraphLoader().load(kb, strict=False)
    assert lenient.problems


def test_kb_detects_prerequisite_cycle(store):
    kb = store.load_kb()
    for c in kb.structure.courses:
        if c.code == "CHE213":
            c.prereq_expr = {"AND": ["CHE311"]}  # CHE311 already needs CHE213
    with pytest.raises(GraphIntegrityError) as exc:
        JSONGraphLoader().load(kb)
    assert any("cycle" in p for p in exc.value.problems)


def test_prereq_expression_and_or_trees():
    expr = {"AND": ["A", {"OR": ["B", "C"]}]}
    assert eval_expr(expr, {"A", "C"})
    assert not eval_expr(expr, {"A"})
    assert not eval_expr(expr, {"B", "C"})
    assert eval_expr(None, set())
    assert eval_expr("A", {"A"})


def test_atomic_write_roundtrip_and_no_tmp_left(tmp_path):
    target = tmp_path / "x" / "plans.json"
    atomic_write_json(target, {"a": 1})
    assert json.loads(target.read_text()) == {"a": 1}
    assert not (target.parent / "plans.json.tmp").exists()


def test_atomic_write_failure_keeps_original(tmp_path, monkeypatch):
    target = tmp_path / "plans.json"
    atomic_write_json(target, {"version": 1})

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        atomic_write_json(target, {"version": 2})
    assert json.loads(target.read_text()) == {"version": 1}


def test_student_state_loads_with_defaults(store):
    st = store.load_student("S1024")
    assert st.profile.backlog_codes == {"CHE213"}
    assert st.goals.weight("BACKLOG") == 0.25
    assert st.plans.current() is None
    assert st.calendar["version"] == 15  # the Calendar Object's sample (D36: the only calendar)
