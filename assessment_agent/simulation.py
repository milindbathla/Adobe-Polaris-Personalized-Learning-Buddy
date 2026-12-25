"""Simulated student (Adobe PS: "create student personas and simulate their journeys").

The student has hidden TRUE parameters the engine never sees. Each answer is sampled from
them: per-layer pass probabilities give the correct/incorrect outcome and the true failing
layer; response time is lognormal; confidence follows the student's (miscalibrated) belief.
For open formats (code, short text, rubric tasks) the LLM only writes answer text matching the
sampled outcome; code is then run against the item's unit tests and text is graded by the
LLM judge twice (doc step 5). Ground truth is logged next to the engine's estimates so the
engine can be checked (e.g. did blame find the true failing layer?).
"""
from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .llm_client import LLMClient, LLMError
from .grading import GradingError, judge_answer
from .prompts import student_answer_prompt
from .schemas import Item
from .signals import sigmoid
from .validator import function_name, run_tests

LAYER_ORDER = ["L1", "L2", "L3", "L4", "L5"]


@dataclass
class SimParams:
    true_theta: dict[str, float]
    layer_offset: dict[str, float] = field(default_factory=dict)   # e.g. weak execution: L4 = -0.5
    speed: float = 0.0               # > 0 faster than expected (log scale)
    time_sd: float = 0.35
    overconfidence: float = 0.10     # added to the student's belief of being right
    hint_prob_when_struggling: float = 0.35
    rapid_guess_prob: float = 0.03
    restate_wrong_if_l1: float = 0.8
    restate_wrong_otherwise: float = 0.1
    item_b_noise_sd: float = 0.3     # true item difficulty = calibrated b0 + noise
    persona_text: str = ""

    def as_rows(self) -> list[tuple[str, Any, str]]:
        return [
            ("sim.true_theta", self.true_theta, "hidden true ability per skill (logit); engine never sees it"),
            ("sim.layer_offset", self.layer_offset, "per-layer ability shift; negative = weaker at that layer"),
            ("sim.speed", self.speed, "log-time offset; >0 faster"), ("sim.time_sd", self.time_sd, "lognormal sd"),
            ("sim.overconfidence", self.overconfidence, "added to belief of being right before mapping to 1/2/3"),
            ("sim.hint_prob_when_struggling", self.hint_prob_when_struggling, "P(ask hint) when P(correct) < 0.45"),
            ("sim.rapid_guess_prob", self.rapid_guess_prob, "P(answer without engaging)"),
            ("sim.restate_wrong", f"{self.restate_wrong_if_l1} if true L1 else {self.restate_wrong_otherwise}",
             "restate-check behaviour"),
            ("sim.item_b_noise_sd", self.item_b_noise_sd, "true item difficulty = b0 + N(0, sd)"),
        ]


class SimulatedStudent:
    def __init__(self, params: SimParams, llm: LLMClient | None, seed: int = 11,
                 judge_llm: LLMClient | None = None):
        self.p = params
        self.llm = llm
        self.judge_llm = judge_llm or llm
        self.rng = random.Random(seed)
        self.true_b: dict[str, float] = {}

    # ------------------------------------------------------------------ sampling
    def _layer_probs(self, item: Item, hints: int) -> list[tuple[str, float]]:
        b = self.true_b.setdefault(item.item_id, item.difficulty_b0 + self.rng.gauss(0, self.p.item_b_noise_sd))
        n = max(1, len(item.layers))
        out = []
        for ly in item.layers:
            th = self.p.true_theta.get(ly.skill_id, 0.0) + self.p.layer_offset.get(ly.layer, 0.0) + 0.3 * hints
            out.append((ly.layer, sigmoid(th - b) ** (1 / n)))   # product over layers ~ sigmoid(theta - b)
        return out

    def true_p_correct(self, item: Item, hints: int = 0) -> float:
        prod = math.prod(q for _, q in self._layer_probs(item, hints))
        return item.guess_c + (1 - item.guess_c) * prod

    def respond(self, item: Item, t_shown: datetime, attempt_no: int = 1) -> dict[str, Any]:
        rng = self.rng
        p0 = self.true_p_correct(item)
        hints = 1 if (item.hints and p0 < 0.45 and rng.random() < self.p.hint_prob_when_struggling) else 0
        rapid = rng.random() < self.p.rapid_guess_prob
        first_fail = None
        if not rapid:
            for layer, q in self._layer_probs(item, hints):
                if rng.random() > q:
                    first_fail = layer
                    break
        else:
            first_fail = "L1"
        p_true = self.true_p_correct(item, hints)

        # time
        mult = 1.0
        if first_fail == "L1":
            mult = 0.6
        elif first_fail == "L4":
            mult = 1.3
        rt = item.expected_time_s * math.exp(-self.p.speed + rng.gauss(0, self.p.time_sd)) * mult
        if rapid:
            rt = max(1.0, 0.05 * item.expected_time_s)

        # belief -> confidence 1/2/3 (CBM bands: <0.67, 0.67-0.8, >0.8)
        belief = min(0.99, max(0.01, p_true + self.p.overconfidence + rng.gauss(0, 0.1)))
        confidence = 3 if belief > 0.8 else 2 if belief >= 0.67 else 1

        ev: dict[str, Any] = {"attempt_no": attempt_no, "hints_requested": hints, "confidence": confidence,
                              "sim_true_p_correct": round(p_true, 3), "sim_true_failure_layer": first_fail or "",
                              "sim_b_true": round(self.true_b[item.item_id], 3), "sim_rapid": rapid}
        fmt = item.format
        if fmt.startswith("mcq_"):
            correct_opt = next((o for o in item.options if o.correct), None)
            if first_fail is None or (rng.random() < item.guess_c and not rapid):
                chosen = correct_opt
            else:
                tagged = [o for o in item.options if not o.correct and o.failed_layer == first_fail]
                pool = tagged or [o for o in item.options if not o.correct]
                chosen = rng.choice(pool) if not rapid else rng.choice(item.options)
            ev["option_chosen"] = chosen.option_id if chosen else ""
            ev["answer_raw"] = chosen.text if chosen else ""
            if item.stages:
                ev["stage_results"] = self._stages(item, first_fail)
        elif fmt in ("numeric", "staged"):
            ev["final_correct"] = first_fail is None
            ev["stage_results"] = self._stages(item, first_fail)
            ev["answer_raw"] = self._numeric_answer(item, first_fail)
            ev["answer_value"] = ev["answer_raw"]  # the grader's field (submit_attempt requires it for numeric)
        else:
            self._open_answer(item, first_fail, p_true, ev)

        if fmt in ("mcq_4", "numeric", "staged") and first_fail is not None and not rapid:
            wrong = rng.random() < (self.p.restate_wrong_if_l1 if first_fail == "L1" else self.p.restate_wrong_otherwise)
            ev["restate_choice_correct"] = not wrong
        ev["t_shown"] = t_shown.isoformat(timespec="seconds")
        ev["t_submitted"] = (t_shown + timedelta(seconds=rt)).isoformat(timespec="seconds")
        ev["response_time_s"] = round(rt, 1)
        return ev

    def _stages(self, item: Item, first_fail: str | None) -> dict[str, bool]:
        out = {}
        for st in item.stages:
            if first_fail is None or st.layer not in LAYER_ORDER:
                out[st.stage_id] = first_fail is None
            else:
                out[st.stage_id] = LAYER_ORDER.index(st.layer) < LAYER_ORDER.index(first_fail)
        return out

    def _numeric_answer(self, item: Item, first_fail: str | None) -> str:
        key = item.answer_key.get("value") if isinstance(item.answer_key, dict) else item.answer_key
        unit = item.answer_key.get("unit", "") if isinstance(item.answer_key, dict) else ""
        try:
            v = float(re.findall(r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?", str(key))[0])
        except (IndexError, ValueError):
            return str(key) if first_fail is None else "(wrong value)"
        f = {None: 1.0, "L5": 100.0, "L4": 1 + self.rng.choice([-1, 1]) * self.rng.uniform(0.08, 0.2),
             "L3": 1 + self.rng.choice([-1, 1]) * self.rng.uniform(0.3, 0.6), "L2": self.rng.uniform(0.3, 0.6),
             "L1": self.rng.uniform(1.5, 2.5)}.get(first_fail, 0.5)
        return f"{v * f:.4g} {unit}".strip()

    def _open_answer(self, item: Item, first_fail: str | None, p_true: float, ev: dict[str, Any]) -> None:
        target = "fully correct" if first_fail is None else ("partly correct" if p_true > 0.35 else "weak")
        answer, scratch = "", ""
        if self.llm is not None:
            try:
                s, u = student_answer_prompt(item, self.p.persona_text, target, first_fail)
                r = self.llm.complete_json(s, u, purpose="sim_student_answer", temperature=0.8)
                answer, scratch = str(r.get("answer", "")), str(r.get("scratchpad", ""))
            except (LLMError, AttributeError) as e:
                answer = f"(simulation could not produce an answer: {e})"
        ev["answer_raw"], ev["scratchpad"] = answer, scratch
        if item.format == "code":
            res, err = run_tests(_strip_fences(answer), item.unit_tests, function_name(item.stem))
            ev["test_results"] = res if res is not None else [False] * len(item.unit_tests)
            ev["test_error"] = err
            return
        try:
            ev.update(judge_answer(item, answer, scratch, self.judge_llm))  # same judge as the live API
        except GradingError as e:
            ev.update({"criterion_credit": {}, "judge_agree": False, "judge_runs": {}, "test_error": str(e)})


def _strip_fences(s: str) -> str:
    m = re.search(r"```(?:python)?\s*(.*?)```", s, re.S)
    return m.group(1) if m else s
