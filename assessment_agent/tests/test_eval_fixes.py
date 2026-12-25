"""Fixes from the Sonnet 5.5 evaluation run (out/assessment_eval, Bloom audit report, 2026-11-26).

Fixtures in data/sonnet_eval_items.json are real generated items (synthetic content). Offline: the checker's blind
answer is given directly to the comparison writer.py makes. The run predates
the skill catalogue (D33): the items' survey skills are mapped to catalogue skills on load (``item``); the KB and
the catalogue come from the seeded test database.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from assessment_agent.blueprint import choose_format
from assessment_agent.config import LLMSettings
from assessment_agent.schemas import item_from_dict
from assessment_agent.service import AssessmentService, ServiceError
from assessment_agent.writer import _disagreement

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = json.loads((Path(__file__).parent / "data" / "sonnet_eval_items.json").read_text(encoding="utf-8"))
STUDENT = "S1024"  # a seeded student of the shared record
# one representative catalogue skill per family (the old survey skills' roles)
FAMILY_SKILLS = ["sk_programming", "sk_dsa", "sk_heat_transfer", "sk_eng_math", "sk_data_science",
                 "nc_national_general_studies"]

# Items the engine validated in the run: their keys are the results of their own working.
CONSISTENT = ["core-b2-numeric-3d6197c9c3", "core-b3-numeric-277c10be4d", "core-b3-numeric-80fb61aabd",
              "core-b3-staged-7c4317d9d1", "core-b3-staged-bad330c393", "math-b3-numeric-57c9764137"]
# Wrong keys whose own reference_solution reaches another value (checked by hand, e.g. CSTR 0.667 not 1.43,
# condition number 9003 not 6003, film flow 3.924e-5 not 7.848e-7).
CONTRADICTED = {"core-b3-numeric-1bfa45eb27": 0.667, "core-b3-numeric-209db6bb33": 115.0,
                "core-b3-numeric-20c7ea120b": 4077.7, "core-b3-numeric-6ee1cade23": 313031.0,
                "core-b3-numeric-7a36e80491": 50.0, "core-b3-numeric-7ed8187df3": 2503.5,
                "core-b3-numeric-d0d2010a2b": 5.48, "core-b3-staged-084ecec439": 3.924e-05,
                "core-b3-staged-9dcb82a97c": 4.37, "math-b2-numeric-5b036eb9c7": 9003.0,
                "math-b3-numeric-09e67c625f": 6.3, "math-b3-numeric-34718c88c6": 4.339,
                "math-b3-numeric-a15b5f07a4": 6.143}
def _remap(d: dict) -> dict:
    """Survey skills of the eval run -> catalogue skills: math -> sk_eng_math, prog -> sk_programming, core -> the
    item's course's own first catalogue skill."""
    from assessment_agent import catalog as CAT

    cat = CAT.get()

    def to(s):
        if s in (None, ""):
            return s
        if s == "math":
            return "sk_eng_math"
        if s == "prog":
            return "sk_programming"
        return (cat.skills_for_course(d.get("course_code", "")) or ["sk_heat_transfer"])[0]
    d["skill_primary"], d["skill_secondary"] = to(d["skill_primary"]), to(d.get("skill_secondary"))
    for ly in d.get("layers") or []:
        ly["skill_id"] = to(ly.get("skill_id"))
    for r in d.get("rubric") or []:
        r["skill_id"] = to(r.get("skill_id"))
    if isinstance(d.get("cell"), dict):
        d["cell"]["skill"] = to(d["cell"].get("skill"))
    return d


def item(item_id: str):
    return item_from_dict(_remap(copy.deepcopy(FIXTURES[item_id]["item"])))


@pytest.fixture(scope="module", autouse=True)
def catalog(seeded_ro_url):
    """The real catalogue and KB, loaded once per module (and installed for the helpers above)."""
    svc = AssessmentService(conninfo=seeded_ro_url)
    svc.data()
    return svc


# --------------------------------------------------------------------------- fix 1: wrong keys

@pytest.mark.parametrize("item_id", CONSISTENT)
def test_a_checker_that_reaches_the_key_backs_the_item(item_id):
    it = item(item_id)
    assert _disagreement(it, {"answer": str(it.answer_key["value"]), "problem": ""}) == ""


@pytest.mark.parametrize("item_id,final", sorted(CONTRADICTED.items()))
def test_wrong_keys_are_caught_by_the_checkers_blind_answer(item_id, final):
    # the value the item's own working reaches (checked by hand) is what an independent solver gets
    assert "checker answered" in _disagreement(item(item_id), {"answer": str(final), "problem": "", "working": "w"})


def test_a_checker_problem_rejects_even_a_matching_answer():
    it = item(CONSISTENT[0])
    assert _disagreement(it, {"answer": str(it.answer_key["value"]), "problem": "two readings"}).startswith("checker:")


# --------------------------------------------------------------------------- fix 3: Bloom labels

@pytest.mark.parametrize("skill", FAMILY_SKILLS)
def test_blueprint_never_asks_for_a_calculation_below_bloom_3(skill):
    assert {choose_format(skill, b, slot) for b in (1, 2) for slot in range(6)} == {"mcq_4"}


@pytest.fixture
def svc(seeded_db_url):
    a = AssessmentService(conninfo=seeded_db_url,
                          settings=LLMSettings(model="fake/model", api_key="x", api_keys=["x"], models=["fake/model"]))
    a.register_student(STUDENT)
    yield a
    a.store.close()


@pytest.mark.parametrize("fmt", ["numeric", "staged", "code"])
def test_service_accepts_calculation_cells_at_bloom_2(svc, fmt):  # the web's numeric quiz asks for them (D184)
    ok = svc.build_blueprint(STUDENT, "warmup",
                             cells=[{"skill": "sk_numerical", "bloom_level": 2, "format": fmt, "course_code": "CHE642A"}])
    assert ok["n_slots"] == 1
