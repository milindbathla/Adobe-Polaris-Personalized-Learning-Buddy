"""D55: the assessment engine's teach-back suggestion rules and the misconception signal. Offline."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from assessment_agent import catalog as CAT
from assessment_agent.engine import Engine
from assessment_agent.profile import SkillPrior, StudentProfile
from assessment_agent.teachback_rules import needs

SKILLS = {"sk_reaction_eng": ("Reaction Engineering", "quant"), "sk_heat_transfer": ("Heat Transfer", "quant"),
          "cs_feedback_control": ("Feedback control", "quant"), "sk_numerical": ("Numerical Methods", "quant"),
          "sk_eng_math": ("Engineering Mathematics", "quant"),
          "cs_literature_and_theory_synthesis": ("Literature and theory synthesis", "verbal")}

NOW = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)
S1, S2 = "sk_heat_transfer", "sk_reaction_eng"


@pytest.fixture(autouse=True)
def catalog():
    prev = CAT.get() if CAT.installed() else None
    CAT.install(CAT.Catalog.from_spec(SKILLS))
    yield
    if prev is not None:
        CAT.install(prev)


def engine() -> Engine:
    return Engine.from_profile(StudentProfile("EVAL-TB", priors={S1: SkillPrior(S1, 0.4, 2.0),
                                                                 S2: SkillPrior(S2, 0.4, 2.0)}))


def test_t1_basics_passed_next_level_not_yet():
    e = engine()
    st = e.ensure(S1)
    st.mastery.update(low=0.9, mid=0.4)
    st.band_correct["low"] = 3
    n = needs(e, NOW)
    assert n[0]["skill"] == S1 and n[0]["rule"] == "T1" and n[0]["bloom_target"] == 4


def test_t2_repeated_misconception_from_a_teachback_is_seen():
    e = engine()
    for _ in range(2):  # what record_external_evidence does with a teach-back's open misconception
        e.apply_external(S2, 0.4, 0.3, 3, NOW.isoformat(), ["teachback:103:2:m1"])
    assert e.misconceptions[S2] == ["teachback:103:2:m1"] * 2 and e.layer_wrong["L2"] == 2
    n = [x for x in needs(e, NOW) if x["skill"] == S2]
    assert n and n[0]["rule"] == "T2"


def test_t3_plateau_after_enough_attempts():
    e = engine()
    st = e.ensure(S1)
    st.engaged, st.p_l = 8, 0.55
    assert needs(e, NOW)[0]["rule"] == "T3"


def test_t4_review_due_after_half_lives():
    e = engine()
    st = e.ensure(S1)
    st.engaged = 2
    e.last_practice[S1] = (NOW - timedelta(days=30)).isoformat()
    e.half_life[S1] = 7.0
    assert [x["rule"] for x in needs(e, NOW) if x["skill"] == S1] == ["T4"]


def test_rules_rank_in_order_and_a_mastered_skill_needs_nothing():
    e = engine()
    a, b = e.ensure(S1), e.ensure(S2)
    a.engaged, a.p_l = 8, 0.55                       # T3
    b.mastery.update(low=0.9, mid=0.3)
    b.band_correct["low"] = 2                         # T1
    assert [x["rule"] for x in needs(e, NOW)] == ["T1", "T3"]
    a.p_l, a.engaged = 0.97, 8
    a.mastery.update(low=0.95, mid=0.95, high=0.95)
    a.band_correct.update(low=3, mid=3)
    e.last_practice[S1] = NOW.isoformat()
    assert all(x["skill"] != S1 for x in needs(e, NOW))


def test_skills_filter():
    e = engine()
    e.ensure(S1).engaged, e.ensure(S1).p_l = 8, 0.55
    e.ensure(S2).engaged, e.ensure(S2).p_l = 8, 0.55
    assert [x["skill"] for x in needs(e, NOW, [S2])] == [S2]
