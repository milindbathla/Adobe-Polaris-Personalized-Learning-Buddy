"""Every refusal says why (build plan R4): reason facts from kernel rejections, with and without retrieval."""
from __future__ import annotations

from orchestrator.contracts.schemas import EngineResult
from orchestrator.kernel.orchestrator import Outcome



def test_engine_codes_and_rule_ids_become_plain_reasons(h):
    o = Outcome()
    rule_id = next(iter(h.orc.engines.kb.ug_rules))
    h.orc._explain_rejection(o, EngineResult(command_id="c", status="ERROR",
                                             reason_codes=["ONE_TEST_PER_DAY", rule_id, "SOME_NEW_CODE"]))
    text = " ".join(o.lines)
    assert "one test a day" in text and "breaks a rule" in text and "some new code" in text
    assert "SOME_NEW_CODE" not in text and "ONE_TEST_PER_DAY" not in text
    assert [f["fact_id"].split(":")[1] for f in o.facts] == ["ONE_TEST_PER_DAY", rule_id, "SOME_NEW_CODE"]


def test_an_empty_rejection_still_explains(h):
    o = Outcome()
    h.orc._explain_rejection(o, EngineResult(command_id="c", status="ERROR", reason_codes=[]))
    assert o.lines and "nothing changed" in o.lines[0]
