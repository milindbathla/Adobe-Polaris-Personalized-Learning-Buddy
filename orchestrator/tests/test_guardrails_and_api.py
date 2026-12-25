"""Guardrails (main 9), turn-pipeline details (3), and the HTTP API."""
from __future__ import annotations



from .conftest import SID


# ---------------------------------------------------------------- UG rulebook in the engines adapter
def test_pin_check_cites_the_ug_manual_and_adds_rulebook_only_violations(h):
    eng = h.orc.engines
    eng.ensure_plan(SID)
    off = eng.pin_check(SID, "CHE313", "2028-EVEN")  # ODD-only course
    entry = next(x for x in off.unsat_core if x["rule_id"] == "NOT_OFFERED")
    assert off.status == "INFEASIBLE" and entry["ug_rule_id"] == "7.1.3-OFFERED"
    assert entry["source"] == "UG Manual (2017) §7.1.3"
    late = eng.pin_check(SID, "CHE324", "2031-ODD")  # semester 13: beyond the 12-semester B.Tech maximum
    core = {x["rule_id"]: x for x in late.unsat_core}
    assert late.status == "INFEASIBLE" and "8.1-MAX-DURATION" in core
    assert "beyond the maximum programme duration" in core["8.1-MAX-DURATION"]["text"]
    # a pin the plan can hold (which one depends on the plan's other placements, so look for one)
    terms = [tp["term"] for tp in eng.current_plan(SID)["semester_plan"]["terms"]]
    ok = next(r for r in (eng.pin_check(SID, c, t) for c in ("CHE324", "CHE325", "CHE321", "MTH302") for t in terms)
              if r.status == "OK")
    assert "UG_RULES_OK" in ok.reason_codes and ok.data["rulebook"]["checked"]
