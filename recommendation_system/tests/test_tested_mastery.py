"""Tested mastery shrinks the gap: the assessment engine's BKT value moves a tested skill's level,
in memory only."""
from __future__ import annotations

import pytest

from recommendation_system.src.storage import with_calendar


class Tested:
    def __init__(self, values: dict[str, float], levels=None):
        self.values, self.levels = values, levels

    def tested(self, student_id: str) -> dict[str, float]:
        return self.values


def test_a_quiz_replaces_the_stored_value_up_or_down(store):
    def fresh():
        return store.load_inputs("S1024")

    stored = fresh().mastery.skill("sk_dsa").p_mastery
    up = with_calendar(fresh(), None, "S1024", Tested({"sk_dsa": 0.95}))
    assert up.mastery.skill("sk_dsa").p_mastery == pytest.approx(0.95) and up.mastery.skill("sk_dsa").has_practice
    assert up.mastery.skill("sk_dsa").level_estimate == pytest.approx(3.8)
    down = with_calendar(fresh(), None, "S1024", Tested({"sk_dsa": 0.05}))
    assert down.mastery.skill("sk_dsa").p_mastery == pytest.approx(0.05)  # a weak quiz lowers it (one value)
    assert down.mastery.skill("sk_dsa").level_estimate == pytest.approx(0.2)
    assert store.load_inputs("S1024").mastery.skill("sk_dsa").p_mastery == stored  # nothing written back


def test_a_strong_test_closes_the_goal_gap(engine, store):
    before = engine.stage_gap(store.load_student("S1024"))
    assert "sk_dsa" in before
    st = with_calendar(store.load_inputs("S1024"), None, "S1024", Tested({"sk_dsa": 0.95}))
    after = engine.stage_gap(st)
    assert "sk_dsa" not in after or after["sk_dsa"].raw_gap < before["sk_dsa"].raw_gap
