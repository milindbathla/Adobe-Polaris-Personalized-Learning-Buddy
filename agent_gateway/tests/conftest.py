"""Shared fixtures: temp data stores, a deterministic fake LLM, seeded items, and a TestClient.

The assessment engine runs on a fresh clone of the seeded test database (D33): its student is S1024 of the shared
record (the same id the recommender uses) and its skills are catalogue ids."""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from agent_gateway.app import create_app  # noqa: E402
from agent_gateway.calendar_tools import CalendarBundle  # noqa: E402
from assessment_agent.config import LLMSettings  # noqa: E402
from assessment_agent.llm_client import Usage  # noqa: E402
from assessment_agent.schemas import item_from_llm  # noqa: E402
from assessment_agent.service import AssessmentService  # noqa: E402
from recommendation_system.src.service import RecommendationService  # noqa: E402

STUDENT_SAMPLES = ROOT / "data" / "student_state" / "samples"
SID = "S1024"      # one student record shared by both engines
REC_SID = "S1024"
PROG, NUM = "sk_programming", "sk_numerical"
NOW = "2027-02-15T08:00:00+05:30"
CORRECT_TEXT = "16"
STEMS = ["What does this print?\n```python\nx = 2\nfor i in range(3):\n    x = x * 2\nprint(x)\n```",
         "After this snippet runs, which value is stored in total?\n```python\ntotal = 0\nfor k in [7, 9]:\n"
         "    total += k\n```"]


class _NoProvider:
    """A provider module that must never be called from the offline gateway tests."""

    def completion(self, *a, **kw):
        raise AssertionError("FakeLLM reached a provider call")

    def embedding(self, *a, **kw):
        raise AssertionError("FakeLLM reached a provider call")


class FakeLLM:
    """Deterministic stand-in for LLMClient: writes valid prog MCQs, the checker agrees with their keys, and the
    judge looks for the criterion's keyword (quoting the answer verbatim)."""

    def __init__(self, judge_quote_mode: str = "verbatim"):
        self.settings = LLMSettings(model="fake/model", api_key="x", api_keys=["x"], models=["fake/model"])
        self.usage = Usage()
        self._litellm = _NoProvider()
        self.calls: list[str] = []
        self.judge_quote_mode = judge_quote_mode

    def last_model(self) -> str:
        return "fake/model"

    def embed(self, texts):
        return None

    def complete_json(self, system, user, *, purpose, temperature=0.0, seed=None, max_tokens=4096):
        self.calls.append(purpose)
        if purpose == "write_questions":
            # assessment_agent/writer.py: one call writes every slot of a topic group
            slots = json.loads(user.split("(name it in `based_on`):\n")[1].split("\n")[0])
            return {"items": [{
                "slot": sl["slot"], "based_on": "bq1", "stem": STEMS[sl["slot"] % len(STEMS)],
                "layers": [{"layer": "L2"}, {"layer": "L4"}], "reference_solution": "worked: " + CORRECT_TEXT,
                "answer_key": "A", "expected_time_s": 60, "hints": ["Track the variable each iteration."],
                "explanation": "Trace the loop.",
                "options": [{"id": "A", "text": CORRECT_TEXT, "correct": True},
                            {"id": "B", "text": "8", "correct": False, "failed_layer": "L4", "misconception_id": "off_by_one"},
                            {"id": "C", "text": "6", "correct": False, "failed_layer": "L2", "misconception_id": "add_not_mul"},
                            {"id": "D", "text": "12", "correct": False, "failed_layer": "L4", "misconception_id": "slip"}]}
                for sl in slots]}
        if purpose == "check_questions":
            views = json.loads(user.split("Questions to check:\n<data>")[1].split("</data>")[0])
            return {"answers": [{"slot": v["slot"], "working": "traced", "problem": "",
                                 "answer": next(o["id"] for o in v["options"] if o["text"] == CORRECT_TEXT)}
                                for v in views]}
        if purpose == "judge":
            crit = json.loads(user.split("Criteria: <data>")[1].split("</data>")[0])
            answer = user.split("Student answer: <data>")[1].split("</data>")[0]
            out = []
            for c in crit:
                kw = c["text"].split()[-1].strip(".").lower()
                hit = kw in answer.lower()
                q = answer[answer.lower().find(kw):answer.lower().find(kw) + len(kw)] if hit else ""
                if self.judge_quote_mode == "paraphrase" and hit:
                    q = "something the student never wrote"
                out.append({"criterion_id": c["criterion_id"], "verdict": "pass" if hit else "fail", "quote": q,
                            "source": "answer", "confidence": "high"})
            return {"verdicts": out, "first_failing_layer": "", "failing_quote": "",
                    "injection_detected": "ignore" in answer.lower()}
        raise AssertionError(f"unexpected purpose {purpose}")


def make_items(student_id: str = SID):
    # a programming item on the numerical-methods course: its secondary skill is the course's
    base = {"skill_ids": {"primary": PROG, "secondary": NUM},
            "layers": [{"layer": "L2", "skill_id": PROG}, {"layer": "L4", "skill_id": PROG}],
            "source_ref": "course:CHE642A", "course_code": "CHE642A", "explanation": "x [course:CHE642A]",
            "hints": ["think"]}

    def cell(fmt, b, skill=PROG):
        return {"student_id": student_id, "assessment_type": "practice", "skill": skill, "format": fmt,
                "bloom_level": b, "difficulty_band": "medium", "course_code": "CHE642A", "topic": "Newton Raphson",
                "max_item_time_s": 600}

    mcq = item_from_llm({**base, "stem": "What does this print?\n```python\nx = 2\nfor i in range(3):\n    x = x * 2\n"
                         "print(x)\n```", "topic": "Newton Raphson", "answer_key": "A", "expected_time_s": 60,
                         "options": [{"id": "A", "text": "16", "correct": True},
                                     {"id": "B", "text": "8", "correct": False, "failed_layer": "L4", "misconception_id": "off_by_one"},
                                     {"id": "C", "text": "6", "correct": False, "failed_layer": "L2", "misconception_id": "add_not_mul"},
                                     {"id": "D", "text": "12", "correct": False, "failed_layer": "L4", "misconception_id": "slip"}]},
                        cell("mcq_4", 2), {"model": "seed"})
    staged = item_from_llm({**base, "stem": "Hand-trace: x=1.0; for i in range(2): x = x - (x*x-2)/(2*x). x?",
                            "topic": "Newton Raphson", "expected_time_s": 120,
                            "answer_key": {"value": 1.41667, "unit": "", "tolerance": 0.01},
                            "stages": [{"stage_id": "S1", "prompt": "x after step 1", "layer": "L2", "answer_key": "1.5"},
                                       {"stage_id": "S2", "prompt": "x after step 2", "layer": "L4", "answer_key": "1.41667"}]},
                           cell("staged", 3), {"model": "seed"})
    code = item_from_llm({**base, "stem": "Write `double(x)` returning 2*x.", "topic": "Newton Raphson",
                          "reference_solution": "def double(x):\n    return 2*x\n", "expected_time_s": 120,
                          "unit_tests": [{"input": [1], "expected": 2}, {"input": [0], "expected": 0},
                                         {"input": [-3], "expected": -6}]}, cell("code", 3), {"model": "seed"})
    text = item_from_llm({**base, "skill_ids": {"primary": NUM, "secondary": None},
                          "layers": [{"layer": "L2", "skill_id": NUM}],
                          "stem": "Why is RK4 inefficient for stiff systems, and what would you use?",
                          "topic": "Stiffness and Stability of algorithms", "expected_time_s": 180,
                          "rubric": [{"text": "Says explicit methods need tiny steps for stability", "layer": "L2",
                                      "weight": 1, "anchor_pass": "unstable unless h tiny", "anchor_fail": "not accurate",
                                      "source_ref": "course:CHE642A#Stiffness"},
                                     {"text": "Recommends an implicit method such as BDF", "layer": "L2", "weight": 1,
                                      "anchor_pass": "use BDF", "anchor_fail": "use RK45",
                                      "source_ref": "course:CHE642A#Stiffness"}]},
                         cell("short_text", 4, NUM), {"model": "seed"})
    for it in (mcq, staged, code, text):
        it.status = "validated"
    return {"mcq": mcq, "staged": staged, "code": code, "text": text}


@pytest.fixture
def fake_llm():
    return FakeLLM()


@pytest.fixture
def services(tmp_path, fake_llm, seeded_db_url):
    rec_dir = tmp_path / "rec"
    shutil.copytree(ROOT / "recommendation_system" / "data", rec_dir)
    shutil.copytree(STUDENT_SAMPLES / "recommendation", rec_dir / "students")
    a = AssessmentService(conninfo=seeded_db_url,
                          settings=LLMSettings(model="fake/model", api_key="x", api_keys=["x"], models=["fake/model"]))
    a._llm = a._vllm = fake_llm  # inject: no network
    a.data()  # load and install the skill catalogue (make_items parses items against it)
    r = RecommendationService(str(rec_dir))
    yield a, r
    a.store.close()


@pytest.fixture
def items(services):
    a, _ = services
    its = make_items()
    for it in its.values():
        a.store.save_item(it)
    return its


@pytest.fixture
def calendar(tmp_path):
    cal_dir = tmp_path / "cal"
    shutil.copytree(ROOT / "calander object" / "data", cal_dir)  # never touch the real calendar data
    shutil.copytree(STUDENT_SAMPLES / "calendar", cal_dir / "students")
    return CalendarBundle(str(cal_dir))


@pytest.fixture
def client(services, calendar, tmp_path):
    a, r = services
    return TestClient(create_app(a, r, api_key="", audit_path=str(tmp_path / "audit.jsonl"), calendar=calendar))


@pytest.fixture
def registered(client):
    resp = client.put(f"/assessment/students/{SID}", json={})
    assert resp.status_code == 200, resp.text
    return resp.json()["result"]
