"""CSV export for reviewing generated assessment quality.

questions.csv   one row per item (validated and rejected), with tags, key, validator verdicts
rubrics.csv     one row per rubric criterion (traceable: criterion_id -> item -> source_ref)
blueprint.csv   the cells the engine requested, per student
summary.json    counts, rejection reasons, token usage
"""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any

from .blueprint import Cell
from .schemas import Item
from .taxonomy import BLOOM, bloom_band

QUESTION_COLS = [
    "student_id", "assessment_type", "item_id", "version", "status", "rejection_reasons",
    "skill_primary", "skill_secondary", "bloom_level", "bloom_name", "bloom_band", "bloom_original",
    "format", "requested_difficulty_band", "llm_difficulty_label", "difficulty_b0", "guess_c",
    "discrimination_a", "expected_time_s", "rapid_guess_s", "p_hat_for_student",
    "stem", "option_A", "option_B", "option_C", "option_D", "correct_option", "answer_key",
    "distractor_tags", "layers", "stages", "unit_tests_n", "reference_solution", "hints", "n_rubric_criteria",
    "rubric_weight_sum", "explanation", "source_ref", "course_code", "module_id",
    "grounded_on_builtin_outline_only", "validator_checks", "model", "prompt_version", "seed", "cell_reason",
]
RUBRIC_COLS = [
    "student_id", "item_id", "item_status", "criterion_id", "version", "text", "layer", "skill_id",
    "bloom_level", "weight", "anchor_pass", "anchor_fail", "source_ref", "author", "validated_by",
]


def _j(x: Any) -> str:
    return json.dumps(x, ensure_ascii=False, default=str) if x not in (None, "", [], {}) else ""


def question_row(item: Item, p_hat: float | None) -> dict[str, Any]:
    opts = {o.option_id.upper()[:1]: o.text for o in item.options}
    correct = next((o.option_id for o in item.options if o.correct), "")
    checks = item.gen_meta.get("validator", {})
    fails = [f"{k}: {v.get('note', '')}".rstrip(": ") for k, v in checks.items() if not v.get("ok", True)]
    return {
        "student_id": item.cell.get("student_id"), "assessment_type": item.cell.get("assessment_type"),
        "item_id": item.item_id, "version": item.version, "status": item.status,
        "rejection_reasons": " | ".join(fails),
        "skill_primary": item.skill_primary, "skill_secondary": item.skill_secondary or "",
        "bloom_level": item.bloom_level, "bloom_name": BLOOM[item.bloom_level], "bloom_band": bloom_band(item.bloom_level),
        "bloom_original": item.gen_meta.get("bloom_original", ""),
        "format": item.format, "requested_difficulty_band": item.cell.get("difficulty_band"),
        "llm_difficulty_label": item.difficulty_label, "difficulty_b0": item.difficulty_b0,
        "guess_c": round(item.guess_c, 3), "discrimination_a": item.discrimination_a,
        "expected_time_s": item.expected_time_s, "rapid_guess_s": item.rapid_guess_s,
        "p_hat_for_student": "" if p_hat is None else round(p_hat, 3),
        "stem": item.stem, "option_A": opts.get("A", ""), "option_B": opts.get("B", ""),
        "option_C": opts.get("C", ""), "option_D": opts.get("D", ""), "correct_option": correct,
        "answer_key": _j(item.answer_key) if not isinstance(item.answer_key, str) else item.answer_key,
        "distractor_tags": _j({o.option_id: {"misconception": o.misconception_id, "layer": o.failed_layer}
                               for o in item.options if not o.correct}),
        "layers": _j([{"layer": ly.layer, "skill": ly.skill_id, "what": ly.description} for ly in item.layers]),
        "stages": _j([{"id": s.stage_id, "prompt": s.prompt, "layer": s.layer, "key": s.answer_key}
                      for s in item.stages]),
        "unit_tests_n": len(item.unit_tests), "reference_solution": item.reference_solution,
        "hints": _j(item.hints), "n_rubric_criteria": len(item.rubric),
        "rubric_weight_sum": sum(r.weight for r in item.rubric) if item.rubric else "",
        "explanation": item.explanation, "source_ref": item.source_ref, "course_code": item.course_code,
        "module_id": item.module_id,
        "grounded_on_builtin_outline_only": checks.get("grounded_on_builtin_outline_only", {}).get("flag", ""),
        "validator_checks": _j({k: v.get("ok") for k, v in checks.items()}),
        "model": item.gen_meta.get("model"), "prompt_version": item.gen_meta.get("prompt_version"),
        "seed": item.gen_meta.get("seed"), "cell_reason": item.cell.get("reason"),
    }


def write_outputs(out_dir: str | Path, items: list[Item], p_hats: dict[str, float], cells: list[Cell],
                  failures: list[dict[str, Any]], usage: dict[str, Any]) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "questions.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=QUESTION_COLS)
        w.writeheader()
        for it in items:
            w.writerow(question_row(it, p_hats.get(it.item_id)))
    with (out / "rubrics.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RUBRIC_COLS)
        w.writeheader()
        for it in items:
            for r in it.rubric:
                w.writerow({"student_id": it.cell.get("student_id"), "item_id": it.item_id,
                            "item_status": it.status, "criterion_id": r.criterion_id, "version": r.version,
                            "text": r.text, "layer": r.layer, "skill_id": r.skill_id, "bloom_level": r.bloom_level,
                            "weight": r.weight, "anchor_pass": r.anchor_pass, "anchor_fail": r.anchor_fail,
                            "source_ref": r.source_ref, "author": r.author, "validated_by": r.validated_by})
    with (out / "blueprint.csv").open("w", newline="", encoding="utf-8") as f:
        rows = [c.as_dict() for c in cells]
        if rows:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    with (out / "items.jsonl").open("w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it.to_dict(), ensure_ascii=False, default=str) + "\n")

    reasons: Counter[str] = Counter()
    for it in items:
        for k, v in it.gen_meta.get("validator", {}).items():
            if not v.get("ok", True):
                reasons[k] += 1
    summary = {
        "items_total": len(items),
        "validated": sum(it.status == "validated" for it in items),
        "rejected": sum(it.status == "rejected" for it in items),
        "generation_failures": len(failures),
        "acceptance_rate": round(sum(it.status == "validated" for it in items) / max(1, len(items) + len(failures)), 3),
        "rejections_by_check": dict(reasons.most_common()),
        "by_format": dict(Counter(it.format for it in items)),
        "by_bloom": dict(Counter(it.bloom_level for it in items)),
        "bloom_relabelled": sum("bloom_original" in it.gen_meta for it in items),
        "builtin_grounding_only": sum(bool(it.gen_meta.get("validator", {})
                                           .get("grounded_on_builtin_outline_only", {}).get("flag"))
                                      for it in items),
        "llm_usage": usage,
        "generation_failure_samples": failures[:20],
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    return summary
