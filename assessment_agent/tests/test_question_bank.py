"""The question bank and the writer (writer.py): exemplar choice, and the write -> blind check -> one rewrite loop.
A synthetic bank and a scripted model: no institute data, no database, no provider call."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from assessment_agent import catalog as CAT
from assessment_agent import config as C
from assessment_agent import writer as W
from assessment_agent.blueprint import Cell
from assessment_agent.question_bank import BankQuestion, QuestionBank


def _q(qid, course, topic, text, qtype="descriptive", answer="a", solution=""):
    return BankQuestion(qid, course, course[:2], topic, "", text, qtype, answer, solution)


BANK = QuestionBank([
    _q("q1", "CS330A", "Page Replacement Algorithms", "Compute the number of page faults under FIFO for the string "
       "7 0 1 2 0 3 with 3 frames.", "numeric"),
    _q("q2", "CS330A", "Page Replacement Algorithms", "Explain Belady's anomaly."),
    _q("q3", "CS330A", "Scheduling", "Define a context switch."),
    _q("q4", "BSE312", "PCR Primer Design", "Design primers for a 500 bp amplicon."),
    _q("q5", "CHE331", "Isothermal design of reactors", "Find the CSTR volume for 80% conversion of a first-order "
       "reaction with k = 0.2 per minute and a feed of 5 L per minute.", "numeric", "100 L", "V = F X / (k (1-X))"),
])


def test_exemplars_come_from_the_course_and_the_topic():
    ex = BANK.exemplars(courses=["CS330"], topic="page replacement", skill_name="Operating Systems")
    assert {q.question_id for q in ex} == {"q1", "q2"}


def test_an_exemplar_from_the_own_course_must_share_the_topic():
    # CS330A has questions, but none on deadlocks: no exemplar, rather than a page-replacement question
    assert BANK.exemplars(courses=["CS330"], topic="deadlock detection", skill_name="Operating Systems") == []
    assert [q.question_id for q in BANK.exemplars(courses=["CS330"], topic="scheduling",
                                                   skill_name="Operating Systems")] == ["q3"]


def test_no_off_topic_exemplar_from_another_field():
    # no databases course in the bank: nothing, rather than a biology question that shares a word
    assert BANK.exemplars(courses=[], topic="SQL group by having", skill_name="Databases") == []
    ex = BANK.exemplars(courses=[], topic="CSTR reactor design", skill_name="Reaction Engineering")
    assert [q.question_id for q in ex] == ["q5"]


def test_the_writer_and_checker_see_the_whole_solution():
    v = BANK.questions[4].view()
    assert v["answer"] == "100 L" and v["solution"] == "V = F X / (k (1-X))"


# --------------------------------------------------------------------------- the writer

SKILL = "sk_reaction_eng"


@pytest.fixture(autouse=True)
def catalog():
    prev = CAT.get() if CAT.installed() else None
    CAT.install(CAT.Catalog.from_spec({SKILL: ("Reaction Engineering", "quant")}))
    yield
    if prev is not None:
        CAT.install(prev)


def _mcq(slot, stem, key_text="100 L"):
    wrong = [("40 L", "L4", "forgot_one_minus_x"), ("25 L", "L2", "pfr_formula"), ("400 L", "L5", "unit_slip")]
    return {"slot": slot, "based_on": "q5", "stem": stem, "layers": [{"layer": "L2"}, {"layer": "L4"}],
            "reference_solution": "V = F X / (k (1-X)) = 100 L", "answer_key": "A", "hints": ["Mixed flow."],
            "expected_time_s": 60, "explanation": "Design equation of a CSTR.",
            "options": [{"id": "A", "text": key_text, "correct": True}] +
                       [{"id": i, "text": t, "correct": False, "failed_layer": ly, "misconception_id": m}
                        for i, (t, ly, m) in zip("BCD", wrong)]}


class Model:
    """Writes from `drafts` (one list of items per write call) and answers each check with `checker(item view)`."""

    def __init__(self, drafts, checker):
        self.drafts, self.checker, self.calls = list(drafts), checker, []
        self.usage = SimpleNamespace(as_dict=lambda: {})

    def last_model(self):
        return "fake/model"

    def complete_json(self, system, user, *, purpose, temperature=0.0, **kw):
        self.calls.append(purpose)
        if purpose == "write_questions":
            return {"items": self.drafts.pop(0)}
        views = json.loads(user.split("Questions to check:\n<data>")[1].split("</data>")[0])
        return {"answers": [{"slot": v["slot"], "working": "w", "answer": self.checker(v), "problem": ""}
                            for v in views]}


def _svc(model, bank=BANK):
    return SimpleNamespace(llm=lambda: model, validator_llm=lambda: model, question_bank=bank,
                           settings=SimpleNamespace(gen_temperature=0.7, max_workers=4),
                           catalog=SimpleNamespace(name=lambda s: "Reaction Engineering"), kb=SimpleNamespace())


def _cells(n, topic="CSTR reactor design"):
    return [Cell("S9", "quiz", SKILL, 2, "medium", "mcq_4", 1, 2, 0.4, "t", course_code="CHE331",
                 topic=topic).as_dict() for _ in range(n)]


def _right(view):
    return next(o["id"] for o in view["options"] if o["text"] == "100 L")


def test_two_calls_per_topic_and_the_item_is_traced_to_its_bank_question():
    stems = ["A CSTR with first-order kinetics, k = 0.2 per minute, feed 5 L per minute: volume for 80% conversion?",
             "Which volume does a mixed-flow reactor need for X = 0.8 when k = 0.2/min and v0 = 5 L/min feed rate?"]
    m = Model([[_mcq(0, stems[0]), _mcq(1, stems[1])]], _right)
    out = W.write_group(_svc(m), _cells(2), [])
    assert m.calls == ["write_questions", "check_questions"]
    assert [why for _, why in out] == ["", ""]
    it = out[0][0]
    assert it.source_ref == "bank:q5" and it.topic_matched == "CSTR reactor design" and it.course_code == "CHE331"
    assert it.bloom_level == 2 and it.difficulty_b0 == 0.0


def test_no_bank_question_means_no_call_and_no_question():
    m = Model([], _right)
    out = W.write_group(_svc(m), _cells(1, topic="SQL group by having"), [])
    assert m.calls == [] and out[0][0] is None and out[0][1].startswith("no_bank")


def test_a_disagreement_is_rewritten_once_then_kept():
    stem = "A CSTR with first-order kinetics, k = 0.2 per minute, feed 5 L per minute: volume for 80% conversion?"
    texts = iter(["40 L", "100 L"])  # wrong on the first check, right on the re-check
    m = Model([[_mcq(0, stem)], [_mcq(0, stem + " Give litres.")]],
              lambda v: (lambda t: next(o["id"] for o in v["options"] if o["text"] == t))(next(texts)))
    (it, why), = W.write_group(_svc(m), _cells(1), [])
    assert m.calls == ["write_questions", "check_questions"] * 2 and why == "" and it.stem.endswith("litres.")


def test_a_question_is_rewritten_until_the_round_cap_and_the_job_says_why():
    """The group is rewritten, one missing question at a time, until it has what was asked for; only the cap stops it."""
    stem = "A CSTR with first-order kinetics, k = 0.2 per minute, feed 5 L per minute: volume for 80% conversion?"
    rounds = C.WRITER_MAX_ROUNDS
    m = Model([[_mcq(0, stem)] for _ in range(rounds)], lambda v: next(o["id"] for o in v["options"] if o["text"] == "40 L"))
    (it, why), = W.write_group(_svc(m), _cells(1), [])
    assert len(m.calls) == 2 * rounds and why.startswith(f"after {rounds} rounds: checker answered")


def test_only_the_missing_questions_are_written_again():
    a = "A CSTR with first-order kinetics, k = 0.2 per minute, feed 5 L per minute: volume for 80% conversion?"
    b = "Which volume does a mixed-flow reactor need for X = 0.8 when k = 0.2/min and v0 = 5 L/min feed rate?"
    seen = []
    m = Model([[_mcq(0, a), _mcq(1, b)], [_mcq(1, b + " Give litres.")]],
              lambda v: (seen.append(v["slot"]), next(o["id"] for o in v["options"]
                         if o["text"] == ("40 L" if v["slot"] == 1 and seen.count(1) == 1 else "100 L")))[1])
    out = W.write_group(_svc(m), _cells(2), [])
    assert [why for _, why in out] == ["", ""] and m.calls == ["write_questions", "check_questions"] * 2


def test_a_format_fault_is_rewritten_without_a_check_first():
    stem = "A CSTR with first-order kinetics, k = 0.2 per minute, feed 5 L per minute: volume for 80% conversion?"
    bad = _mcq(0, stem)
    bad["options"] = bad["options"][:3]  # three options for an mcq_4
    m = Model([[bad], [_mcq(0, stem)]], _right)
    (it, why), = W.write_group(_svc(m), _cells(1), [])
    assert m.calls == ["write_questions", "write_questions", "check_questions"] and why == ""
