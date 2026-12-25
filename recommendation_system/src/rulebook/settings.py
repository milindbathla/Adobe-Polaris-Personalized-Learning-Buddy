"""Per-student rule strictness (VeriPlan's flexibility sliders) and SUGC waivers.

* A student may re-weight a SOFT rule (0-100; 0 switches it off) or promote it to hard.
* A student may never relax a HARD rule. Hard rules are lifted only by an SUGC waiver recorded on the academic
  record, and only for rules the manual marks ``waivable_by_sugc``. A waiver may be scoped to one course and/or
  one term; unscoped, it covers every instance of the rule.
"""
from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from .loader import COMPILED, Rulebook


class RuleSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    weight: Optional[int] = Field(default=None, ge=0, le=100)
    treat_as_hard: bool = False


class RuleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: dict[str, RuleSetting] = Field(default_factory=dict)


class Waiver(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_id: str
    reference: str = Field(min_length=1)       # SUGC minute / letter number
    granted_by: str = Field(min_length=1)      # body that granted it, e.g. "SUGC"
    date: str = Field(min_length=1)            # ISO date of the decision
    course: Optional[str] = None
    term: Optional[str] = None

    def covers(self, rule_id: str, binding: dict[str, Any], term_of: dict[str, str]) -> bool:
        if rule_id != self.rule_id:
            return False
        if self.course and self.course not in {_id(v) for v in binding.values()}:
            return False
        if self.term and self.term not in {term_of.get(_id(v), "") for v in binding.values()}:
            return False
        return True


def _id(v: Any) -> str:
    if isinstance(v, dict):
        return str(v.get("id") or v.get("label") or "")
    return str(v)


def validate_settings(settings: RuleSettings, rulebook: Rulebook) -> list[str]:
    errors = []
    for rid, s in sorted(settings.rules.items()):
        r = rulebook.by_id(rid)
        if r is None:
            errors.append(f"{rid}: no such rule")
        elif r.status != COMPILED:
            errors.append(f"{rid}: rule is {r.status.lower()} and cannot be configured")
        elif r.hard and s.weight is not None:
            errors.append(f"{rid}: hard rule; a student cannot relax it (an SUGC waiver is needed)")
    return errors


def validate_waivers(waivers: list[Waiver], rulebook: Rulebook) -> list[str]:
    errors = []
    for w in waivers:
        r = rulebook.by_id(w.rule_id)
        if r is None:
            errors.append(f"{w.rule_id}: no such rule")
        elif not r.waivable_by_sugc:
            errors.append(f"{w.rule_id}: the manual does not allow SUGC to waive this rule")
    return errors


def parse_settings(raw: Any) -> RuleSettings:
    return raw if isinstance(raw, RuleSettings) else RuleSettings.model_validate(raw or {})


def parse_waivers(raw: Any) -> list[Waiver]:
    return [w if isinstance(w, Waiver) else Waiver.model_validate(w) for w in (raw or [])]
