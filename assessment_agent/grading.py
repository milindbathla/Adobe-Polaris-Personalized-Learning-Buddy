"""Grading of real student submissions -> the evidence event the engine consumes.

Deterministic for every keyed format (doc: "Deterministic grading"); the LLM is used only as the
judge for short_text / rubric_task, run twice at temperature 0 under skills/llm-judge/SKILL.md, and
a judge "pass" counts only when its quote is found verbatim in the answer.

Submission fields (all optional except what the format needs):
    option_chosen      mcq: option id
    answer_value       numeric/staged: final value (number or string with a number)
    answer_unit        numeric/staged: unit the student wrote (informational)
    stage_answers      staged / Bloom-3+ MCQ: {"S1": "...", ...}
    code               code: Python source
    test_results       code: [bool, ...] from the caller's own sandbox (used instead of running code)
    answer_raw         short_text / rubric_task: the answer text (also the raw record for any format)
    scratchpad         rough work (used by the judge to locate the failing step)
    confidence         1 | 2 | 3 (certainty-based marking)
    hints_requested    int
    restate_choice_correct  bool, optional restate check after a wrong answer
    t_shown, t_submitted    ISO timestamps; or response_time_s
"""
from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any

from . import config as C
from .llm_client import LLMClient, LLMError
from .prompts import JUDGE_PROMPT_VERSION, judge_prompt
from .schemas import Item
from .validator import function_name, run_tests


class GradingError(ValueError):
    """The submission cannot be graded as given (missing field, code execution unavailable, ...)."""


_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def _num(x: Any) -> float | None:
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    m = _NUM.search(str(x or "").replace(",", ""))
    return float(m.group()) if m else None


def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9.+\-*/^=()]+", " ", str(s or "").lower()).strip()


def _tokens(s: Any) -> set[str]:
    return {t for t in _norm(s).split() if len(t) > 1}


def _key_value(item: Item) -> tuple[float | None, float]:
    key = item.answer_key
    tol = C.NUMERIC_REL_TOL
    if isinstance(key, dict):
        t = _num(key.get("tolerance"))
        if t is not None:
            tol = min(max(t, 1e-6), C.NUMERIC_REL_TOL)
        return _num(key.get("value")), tol
    return _num(key), tol


def numeric_match(given: Any, key: Any, tol: float) -> tuple[bool, str]:
    """(correct, failure hint). A power-of-ten miss is reported as a reporting/unit slip (L5)."""
    a, k = _num(given), _num(key)
    if a is None or k is None:
        return _norm(given) == _norm(key) and bool(_norm(key)), ""
    if math.isclose(a, k, rel_tol=tol, abs_tol=1e-9):
        return True, ""
    if k != 0 and a != 0:
        ratio = abs(a / k)
        for p in (1e-3, 1e-2, 1e-1, 10, 100, 1000):
            if math.isclose(ratio, p, rel_tol=tol):
                return False, "L5"
    return False, ""


def stage_match(given: Any, key: Any, tol: float) -> bool:
    """Numeric stages compare as numbers; text stages pass on equality or strong token overlap."""
    if _num(key) is not None and _num(given) is not None and len(_NUM.findall(str(key))) == 1:
        return numeric_match(given, key, tol)[0]
    g, k = _tokens(given), _tokens(key)
    if not g or not k:
        return False
    return _norm(given) == _norm(key) or len(g & k) / len(k) >= 0.6


def response_time(sub: dict[str, Any]) -> tuple[float, str, str]:
    """(seconds, t_shown, t_submitted). Requires response_time_s or both timestamps."""
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    ts, tsub = sub.get("t_shown"), sub.get("t_submitted")
    if ts and tsub:
        rt = (datetime.fromisoformat(tsub) - datetime.fromisoformat(ts)).total_seconds()
        if rt < 0:
            raise GradingError("t_submitted is before t_shown")
        return rt, ts, tsub
    if sub.get("response_time_s") is not None:
        rt = float(sub["response_time_s"])
        return rt, ts or "", tsub or now
    raise GradingError("give response_time_s or both t_shown and t_submitted")


def _quote_in(quote: str, text: str) -> bool:
    n = lambda x: re.sub(r"\s+", " ", x).strip().lower()  # noqa: E731
    return bool(quote) and n(quote) in n(text)


def judge_answer(item: Item, answer: str, scratchpad: str, llm: LLMClient | None, runs: int = 2
                 ) -> dict[str, Any]:
    """Two temperature-0 judge runs -> per-criterion credit (1 both pass, 0.5 one, 0 none) + audit rows."""
    if not item.rubric:
        raise GradingError(f"item {item.item_id} has no rubric criteria to judge")
    if llm is None:
        raise GradingError("an LLM judge is required for short_text / rubric_task answers")
    outs, meta = [], []
    for _ in range(runs):
        try:
            s, u = judge_prompt(item, answer, scratchpad)
            r = llm.complete_json(s, u, purpose="judge", temperature=0.0)
            outs.append({v.get("criterion_id"): v for v in r.get("verdicts", []) if isinstance(v, dict)})
            meta.append({"first_failing_layer": r.get("first_failing_layer", ""),
                         "failing_quote": r.get("failing_quote", ""),
                         "injection_detected": bool(r.get("injection_detected")), "model": llm.last_model()})
        except LLMError as e:
            outs.append({})
            meta.append({"error": str(e)[:200]})
    credit: dict[str, float] = {}
    rows: dict[str, dict[str, Any]] = {}
    agree = True
    for c in item.rubric:
        verdicts = [o.get(c.criterion_id, {}) for o in outs]
        counted, verified = [], []
        for v in verdicts:
            q = str(v.get("quote", ""))
            src = scratchpad if v.get("source") == "scratchpad" else answer
            ok = _quote_in(q, src)
            counted.append(v.get("verdict") == "pass" and ok)
            verified.append(ok or not q)
        credit[c.criterion_id] = sum(counted) / max(1, len(counted))
        agree &= len(set(counted)) <= 1
        rows[c.criterion_id] = {
            **{f"run{i + 1}": (v.get("verdict", "missing") + ("" if verified[i] else " (quote not found: not counted)"))
               for i, v in enumerate(verdicts)},
            **{f"run{i + 1}_quote": str(v.get("quote", "")) for i, v in enumerate(verdicts)},
            "quote_verified": all(verified), "credit": credit[c.criterion_id],
            "confidence": "/".join(str(v.get("confidence", "")) for v in verdicts)}
    return {"criterion_credit": credit, "judge_agree": agree, "judge_runs": rows,
            "judge_meta": {"prompt_version": JUDGE_PROMPT_VERSION, "runs": meta,
                           "injection_detected": any(m.get("injection_detected") for m in meta)}}


def _strip_fences(s: str) -> str:
    m = re.search(r"```(?:python)?\s*(.*?)```", s or "", re.S)
    return m.group(1) if m else (s or "")


def grade(item: Item, sub: dict[str, Any], judge_llm: LLMClient | None = None, attempt_no: int = 1
          ) -> dict[str, Any]:
    """Submission -> evidence event for Engine.process (raw fields only; the engine computes signals)."""
    rt, ts, tsub = response_time(sub)
    conf = sub.get("confidence")
    if conf is not None and conf not in (1, 2, 3):
        raise GradingError("confidence must be 1, 2 or 3")
    ev: dict[str, Any] = {
        "attempt_no": attempt_no, "hints_requested": int(sub.get("hints_requested") or 0), "confidence": conf,
        "t_shown": ts, "t_submitted": tsub, "response_time_s": round(rt, 1),
        "answer_raw": str(sub.get("answer_raw") or ""), "scratchpad": str(sub.get("scratchpad") or ""),
    }
    if sub.get("restate_choice_correct") is not None:
        ev["restate_choice_correct"] = bool(sub["restate_choice_correct"])
    fmt = item.format
    _, tol = _key_value(item)

    if item.stages and sub.get("stage_answers") is not None:
        sa = sub["stage_answers"] or {}
        ev["stage_results"] = {s.stage_id: stage_match(sa.get(s.stage_id), s.answer_key, tol)
                               for s in item.stages if s.stage_id in sa}

    if fmt.startswith("mcq_"):
        oid = str(sub.get("option_chosen") or "").strip().upper()
        if oid not in {o.option_id for o in item.options}:
            raise GradingError(f"option_chosen must be one of {[o.option_id for o in item.options]}")
        ev["option_chosen"] = oid
        ev["answer_raw"] = ev["answer_raw"] or next(o.text for o in item.options if o.option_id == oid)
    elif fmt in ("numeric", "staged"):
        given = sub.get("answer_value")
        if given is None and item.stages and sub.get("stage_answers"):
            given = (sub["stage_answers"] or {}).get(item.stages[-1].stage_id)
        if given is None:
            raise GradingError("numeric/staged items need answer_value (or the final stage's answer)")
        key = item.answer_key.get("value") if isinstance(item.answer_key, dict) else item.answer_key
        ok, hint = numeric_match(given, key, tol)
        ev["final_correct"] = ok
        ev["answer_raw"] = ev["answer_raw"] or f"{given} {sub.get('answer_unit', '')}".strip()
        if hint == "L5" and not ev.get("stage_results"):
            # Right value at the wrong power of ten: direct evidence of a units/reporting slip.
            ev["stage_results"] = {s.stage_id: s.layer != "L5" for s in item.stages} if item.stages else {}
            ev["observed_layer_hint"] = "L5"
    elif fmt == "code":
        if sub.get("test_results") is not None:
            ev["test_results"] = [bool(x) for x in sub["test_results"]]
            if len(ev["test_results"]) != len(item.unit_tests):
                raise GradingError(f"test_results must have {len(item.unit_tests)} entries")
        else:
            if not C.ENABLE_CODE_EXEC:
                raise GradingError("server-side code execution is disabled (ASSESS_ENABLE_CODE_EXEC=0); "
                                   "run the item's unit tests in your own sandbox and send test_results")
            src = _strip_fences(str(sub.get("code") or ""))
            if not src.strip():
                raise GradingError("code items need `code` or `test_results`")
            language = str(sub.get("language") or "python").lower()
            from .polyglot import sandbox_available
            if not sandbox_available():  # refuse: recording every test as failed would be false evidence
                raise GradingError("this server has no OS sandbox, so the code was not run; "
                                   "run the item's unit tests in your own sandbox and send test_results")
            if language == "python":
                res, err = run_tests(src, item.unit_tests, function_name(item.stem) or function_name(item.reference_solution))
            else:
                from .polyglot import run_tests as run_other
                res, err = run_other(src, language, item.stem, item.unit_tests)
            ev["language"] = language
            ev["test_results"] = res if res is not None else [False] * len(item.unit_tests)
            ev["test_error"] = err
            ev["answer_raw"] = src
    else:  # short_text, rubric_task
        if not ev["answer_raw"].strip():
            raise GradingError("open-answer items need answer_raw")
        ev.update(judge_answer(item, ev["answer_raw"], ev["scratchpad"], judge_llm))
    return ev
