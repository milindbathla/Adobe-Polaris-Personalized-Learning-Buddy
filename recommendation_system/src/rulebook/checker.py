"""Check a plan against the compiled rulebook (VeriPlan's model checker, Plan-Then-Verify's verifier stage).

Deterministic and bounded: rules run in rulebook order, quantifiers iterate sorted domains, and each rule has an
evaluation budget. Each rule ends in exactly one outcome:

  PASS           the formula holds (``assumed_facts`` lists any student facts taken from the manual's defaults)
  VIOLATED       counterexample witnesses, each with the binding, the measured quantities, a plain explanation,
                 the section cited and, when one exists, a repair the planner can apply
  WAIVED         every witness is covered by an SUGC waiver on the academic record
  NOT_EVALUATED  the data cannot support a verdict (missing capability or fact); never counted as a pass
  SKIPPED        a soft rule the student weighted to 0
  ERROR          the evaluation budget ran out

Error taxonomy for the validator: hard VIOLATED -> blocking issue; soft VIOLATED -> weighted warning.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from .dsl import BudgetExceeded, Evaluator, MissingData
from .loader import CompiledRule, Rulebook
from .model import PlanModel
from .settings import RuleSettings, Waiver

PASS, VIOLATED, WAIVED, NOT_EVALUATED, SKIPPED, ERROR = (
    "PASS", "VIOLATED", "WAIVED", "NOT_EVALUATED", "SKIPPED", "ERROR")


@dataclass
class Repair:
    kind: str                    # forbid | reject | cap | empty_term
    course: Optional[str] = None
    term: Optional[str] = None
    cap: Optional[int] = None    # in the KB's own credit units


@dataclass
class Witness:
    binding: dict[str, str]
    measures: dict[str, Any]
    message: str
    repair: Optional[Repair] = None
    waived_by: Optional[str] = None
    term: Optional[str] = None                       # plan term of the semester binding, if any
    courses: list[str] = field(default_factory=list)  # course ids named in the binding


@dataclass
class RuleResult:
    rule_id: str
    section: str
    source: str
    text: str
    hard: bool
    weight: int
    outcome: str
    witnesses: list[Witness] = field(default_factory=list)
    reason: Optional[str] = None
    assumed_facts: list[str] = field(default_factory=list)
    penalty: float = 0.0

    def cite(self) -> str:
        return f"{self.rule_id} ({self.source})" if self.source else self.rule_id


@dataclass
class RulebookReport:
    rulebook_sha256: str
    source: str
    results: list[RuleResult]
    credit_unit_factor: float

    @property
    def hard_violations(self) -> list[RuleResult]:
        return [r for r in self.results if r.outcome == VIOLATED and r.hard]

    @property
    def soft_violations(self) -> list[RuleResult]:
        return [r for r in self.results if r.outcome == VIOLATED and not r.hard]

    @property
    def feasible(self) -> bool:
        return not self.hard_violations

    @property
    def soft_penalty(self) -> float:
        return sum(r.penalty for r in self.soft_violations)

    def repairs(self) -> list[tuple[str, Repair]]:
        return [(r.rule_id, w.repair) for r in self.hard_violations for w in r.witnesses
                if w.repair is not None and w.waived_by is None]

    def coverage(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for r in self.results:
            counts[r.outcome] = counts.get(r.outcome, 0) + 1
        return {"counts": counts, "not_evaluated": [{"rule_id": r.rule_id, "reason": r.reason}
                                                    for r in self.results if r.outcome == NOT_EVALUATED]}

    def to_dict(self) -> dict[str, Any]:
        return {"rulebook_sha256": self.rulebook_sha256, "source": self.source, "feasible": self.feasible,
                "credit_unit_factor": self.credit_unit_factor,
                "hard_violations": len(self.hard_violations), "soft_violations": len(self.soft_violations),
                "soft_penalty": self.soft_penalty, "coverage": self.coverage(),
                "results": [asdict(r) for r in self.results]}


def _name(v: Any) -> str:
    if isinstance(v, dict):
        return str(v.get("id") or v.get("label"))
    if isinstance(v, (list, tuple, set)):
        return " or ".join(sorted(_name(x) for x in v))
    return str(v)


class RulebookChecker:
    def __init__(self, rulebook: Rulebook, budget: int = 2_000_000, max_witnesses: int = 20):
        self.rulebook = rulebook
        self.budget = budget
        self.max_witnesses = max_witnesses

    def check(self, model: PlanModel, settings: Optional[RuleSettings] = None,
              waivers: Optional[list[Waiver]] = None, only: Optional[set[str]] = None) -> RulebookReport:
        settings = settings or RuleSettings()
        waivers = waivers or []
        results = []
        for rule in self.rulebook.active():
            if only is not None and rule.id not in only:
                continue
            results.append(self._one(rule, model, settings, waivers))
        return RulebookReport(self.rulebook.sha256, self.rulebook.source, results, model.credit_unit_factor)

    # ------------------------------------------------------------------
    def _one(self, rule: CompiledRule, model: PlanModel, settings: RuleSettings,
             waivers: list[Waiver]) -> RuleResult:
        st = settings.rules.get(rule.id)
        hard = rule.hard or bool(st and st.treat_as_hard)
        weight = rule.weight if (rule.hard or st is None or st.weight is None) else st.weight
        res = RuleResult(rule.id, rule.section, rule.source, rule.text, hard, weight, PASS)
        if not hard and weight == 0:
            res.outcome, res.reason = SKIPPED, "weighted 0 by the student"
            return res
        missing = sorted(rule.requires - model.capabilities)
        if missing:
            res.outcome = NOT_EVALUATED
            res.reason = f"needs data capability {', '.join(missing)}, which this knowledge base does not declare"
            return res
        model.assumed = set()
        ev = Evaluator(model, rule.formula or "", self.budget)
        try:
            raw = ev.violations(rule.ast, {}, limit=self.max_witnesses)
        except MissingData as e:
            res.outcome, res.reason = NOT_EVALUATED, f"missing data: {e}"
            return res
        except BudgetExceeded as e:
            res.outcome, res.reason = ERROR, str(e)
            return res
        res.assumed_facts = sorted(model.assumed)
        if not raw:
            return res
        for v in raw:
            w = self._witness(rule, model, v)
            for wv in waivers:
                if wv.covers(rule.id, v["binding"], {**model.term_of, **self._course_terms(model)}):
                    w.waived_by = f"{wv.granted_by} {wv.reference} ({wv.date})"
                    break
            res.witnesses.append(w)
        open_w = [w for w in res.witnesses if w.waived_by is None]
        if not open_w:
            res.outcome = WAIVED
            return res
        res.outcome = VIOLATED
        if not hard:
            res.penalty = float(weight * (len(open_w) if rule.per_instance else 1))
        return res

    @staticmethod
    def _course_terms(model: PlanModel) -> dict[str, str]:
        return {c: model.semesters[i]["term"] for c, i in model.placement.items()}

    def _witness(self, rule: CompiledRule, model: PlanModel, v: dict[str, Any]) -> Witness:
        b = v["binding"]
        names = {k: _name(x) for k, x in b.items()}
        s = b.get("s") if isinstance(b.get("s"), dict) else None
        fields: dict[str, Any] = dict(names)
        limit = None
        if s is not None:
            fields.update(term=s["term"], season=s["season"], load=_fmt(model.load(s)))
            limit = self._limit(rule.id, model, s)
            if limit is not None:
                fields["limit"] = _fmt(limit)
        msg = None
        if rule.message:
            try:
                msg = rule.message.format(**fields)
            except (KeyError, IndexError):
                msg = None
        if msg is None:
            where = ", ".join(f"{k}={x}" for k, x in names.items())
            msg = rule.text + (f" [{where}]" if where else "")
        courses = sorted({_name(x) for k, x in b.items() if isinstance(x, dict) and "credits" in x}
                         | {str(x) for x in b.values() if isinstance(x, str) and x in model.courses}
                         | {str(y) for x in b.values() if isinstance(x, list) for y in x})
        return Witness(binding=names, measures={k: _fmt(x) for k, x in v["measures"].items()},
                       message=f"{msg} — {rule.source or rule.id}", repair=self._repair(rule, model, b, s, limit),
                       term=s["term"] if s else None, courses=courses)

    @staticmethod
    def _limit(rule_id: str, model: PlanModel, s: dict[str, Any]) -> Optional[float]:
        p = model.rulebook.parameters
        f = model.facts
        if rule_id == "6.1.5-MAX-LOAD":
            cpi = f.get("cpi") or 0
            return p["overload_max_credits"] if cpi >= p["overload_cpi"] else p["max_credits"]
        if rule_id == "6.1.6-SUMMER-MAX":
            return p["summer_max_credits"]
        if rule_id == "6.1.5-MIN-LOAD":
            return p["probation_min_credits"] if s["label"] in f.get("probation_semesters", []) else p["min_credits"]
        return None

    @staticmethod
    def _repair(rule: CompiledRule, model: PlanModel, b: dict[str, Any], s: Optional[dict[str, Any]],
                limit: Optional[float]) -> Optional[Repair]:
        kind = rule.repair
        term = s["term"] if s else None
        if kind == "forbid_c" and "c" in b and term:
            return Repair("forbid", course=_name(b["c"]), term=term)
        if kind == "forbid_d" and "d" in b and term:
            return Repair("forbid", course=_name(b["d"]), term=term)
        if kind == "reject_d" and "d" in b:
            return Repair("reject", course=_name(b["d"]))
        if kind == "cap_term" and term and limit is not None:
            return Repair("cap", term=term, cap=int(math.floor(limit / model.credit_unit_factor + 1e-9)))
        if kind == "empty_term" and term:
            return Repair("empty_term", term=term)
        return None


def _fmt(x: Any) -> Any:
    if isinstance(x, float):
        return int(x) if x.is_integer() else round(x, 1)
    return x
