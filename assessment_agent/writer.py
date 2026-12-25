"""Question writing (D118): new questions are variants of the bank questions on the topic, and a second model
answers each one before it is kept.

A job's slots are grouped by course, topic and skill. Each group costs two calls:
1. one write call for all its questions, each a variant of one of up to ``bank_exemplars`` bank questions on the
   topic (with its key, working, layers, tagged distractors and hints);
2. one check call, where a second model (LLM_VALIDATOR_MODELS, else the same one) answers them blind with the same
   bank questions and their solutions in hand. Code compares its answers with the keys.
A question that breaks a format rule, repeats a stem or disagrees with the checker is rewritten once, with the
problem as the note, and checked again; if it still fails it is dropped. A topic with no bank question gets none.
Bloom level and difficulty band come from the slot; the item's starting difficulty is the band's logit.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import config as C
from .blueprint import Cell
from .grading import numeric_match
from .llm_client import LLMError
from .prompts import PROMPT_VERSION_FULL, check_prompt, write_prompt
from .schemas import Item, SchemaError, item_from_llm
from .validator import format_checks, jaccard, run_code_tests

log = logging.getLogger(__name__)


def bank_for(svc: Any, cell: dict[str, Any]) -> list[Any]:
    """The cell's bank questions: its course first, then the catalogue courses named for its skill."""
    name = svc.catalog.name(cell["skill"])
    courses = [cell["course_code"]] if cell.get("course_code") else []
    if hasattr(svc.kb, "courses_titled"):
        courses += [c for c in svc.kb.courses_titled(name) if c not in courses]
    return svc.question_bank.exemplars(courses=courses, topic=cell.get("topic") or "", skill_name=name,
                                       k=C.BANK_EXEMPLARS)


def _rows(raw: Any, key: str) -> dict[int, dict[str, Any]]:
    rows = raw.get(key) if isinstance(raw, dict) else raw
    out = {}
    for r in rows if isinstance(rows, list) else []:
        try:
            out[int(r["slot"])] = r
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _build(raw: dict[str, Any], cell: dict[str, Any], bank: list[Any], model: str) -> Item:
    ids = [q.question_id for q in bank]
    based_on = str(raw.get("based_on") or "")
    meta = {"model": model, "prompt_version": PROMPT_VERSION_FULL, "grounding": "question_bank",
            "bank_exemplars": ids, "based_on": based_on}
    it = item_from_llm({**raw, "bloom_level": cell["bloom_level"]}, cell, meta)
    it.course_code = cell.get("course_code") or ""
    it.topic = it.topic_matched = cell.get("topic") or ""
    it.source_ref = f"bank:{based_on if based_on in ids else ids[0]}"
    it.difficulty_b0 = C.DIFFICULTY_BAND_LOGIT.get(cell["difficulty_band"], 0.0)
    return it


def _disagreement(it: Item, ans: dict[str, Any] | None) -> str:
    """Why the checker does not back the item; empty when it does."""
    if not ans:
        return "the checker gave no answer"
    if str(ans.get("problem") or "").strip():
        return f"checker: {ans['problem']}"
    got = ans.get("answer")
    if it.format.startswith("mcq_"):
        ok = str(got or "").strip().upper()[:1] == str(it.answer_key or "").strip().upper()[:1]
    elif it.format in ("numeric", "staged"):
        key = it.answer_key.get("value") if isinstance(it.answer_key, dict) else it.answer_key
        ok = numeric_match(got, key, C.KEY_CHECK_REL_TOL)[0]
    else:
        ok = True  # code and open formats: the checker judged the given solution and rubric (problem empty)
    if not ok:
        return f"checker answered {got!r}, key is {it.answer_key!r}; its working: {str(ans.get('working'))[:600]}"
    if it.format == "code":
        passed, note = run_code_tests(it)  # None when code execution is off
        if passed is False:
            return note
    return ""


def write_group(svc: Any, cells: list[dict[str, Any]], avoid: list[str]) -> list[tuple[Item | None, str]]:
    """(item, why it failed) per cell; why is empty for a kept item."""
    bank = bank_for(svc, cells[0])
    if not bank:
        return [(None, "no_bank: the question bank has no question on this topic")] * len(cells)
    out: dict[int, tuple[Item | None, str]] = {i: (None, "not written") for i in range(len(cells))}
    redo: dict[int, tuple[Any, str]] = {}
    todo = list(range(len(cells)))
    for _ in range(C.WRITER_MAX_ROUNDS):  # write, check, then write again only what is still missing
        try:
            llm = svc.llm()
            raws = _rows(llm.complete_json(*write_prompt({i: cells[i] for i in todo}, bank, avoid, redo or None),
                                           purpose="write_questions", temperature=svc.settings.gen_temperature,
                                           max_tokens=C.WRITER_MAX_TOKENS),
                         "items")
            model = llm.last_model()
        except LLMError as e:
            return [out[i] if i not in todo else (None, f"writer: {e}") for i in range(len(cells))]
        built: dict[int, Item] = {}
        for i in todo:
            raw = raws.get(i)
            if raw is None:
                out[i] = (None, "the writer returned no question for this slot")
                continue
            try:
                it = _build(raw, cells[i], bank, model)
            except (SchemaError, KeyError, TypeError, ValueError) as e:
                out[i], redo[i] = (None, f"schema: {e}"), (raw, f"schema: {e}")
                continue
            bad = format_checks(it)
            if any(jaccard(it.stem, s) >= C.DEDUPE_THRESHOLD for s in avoid + [b.stem for b in built.values()]):
                bad.append("repeats an existing question")
            if bad:
                out[i], redo[i] = (it, "; ".join(bad)), (raw, "; ".join(bad))
            else:
                built[i] = it
        if built:
            try:
                answers = _rows(svc.validator_llm().complete_json(*check_prompt(built, bank),
                                                                  purpose="check_questions", max_tokens=C.CHECKER_MAX_TOKENS), "answers")
            except LLMError as e:
                answers, why_all = {}, f"checker: {e}"
            else:
                why_all = ""
            for i, it in built.items():
                why = why_all or _disagreement(it, answers.get(i))
                out[i] = (it, why)
                if why:
                    redo[i] = (raws[i], why)
                else:
                    avoid.append(it.stem)
        todo = [i for i in todo if out[i][1]]
        redo = {i: redo[i] for i in todo if i in redo}
        if not todo:
            break
    # the cap was hit with questions still missing: say so, so the job tells how many it got and why
    return [(it, f"after {C.WRITER_MAX_ROUNDS} rounds: {why}" if why else "") for it, why in (out[i] for i in range(len(cells)))]


def run_job(svc: Any, job: dict[str, Any], student_id: str, slots: list[dict[str, Any]], now: Any) -> None:
    """The service's generation job. The job record keeps its contract (status, done_slots, validated_item_ids,
    rejected_item_ids, failed_slots, reject_reasons, llm_usage) for the gateway and the web app."""
    lock = threading.Lock()
    try:
        job["status"] = "running"
        svc.store.save_job(job)
        shared = bool(job.get("shared"))
        # a shared-bank job checks repeats against the shared bank, not the host student's own items
        seen = [it for it in svc.store.iter_items(None if shared else student_id, "validated")
                if not shared or not (it.cell or {}).get("student_id")]
        groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for sl in slots:
            cell = Cell(**{k: v for k, v in sl.items() if k in Cell.__dataclass_fields__}).as_dict()
            if shared:  # shared items are for any student
                cell["student_id"] = None
            groups.setdefault((cell["course_code"], cell["topic"], cell["skill"]), []).append(cell)

        def work(key: tuple[str, str, str]) -> None:
            avoid = [it.stem for it in seen if (it.course_code, it.topic_matched) == key[:2]][-15:]
            results = write_group(svc, groups[key], avoid)
            with lock:
                for cell, (it, why) in zip(groups[key], results):
                    if it is not None:
                        it.status = "rejected" if why else "validated"
                        svc.store.save_item(it)
                        job["rejected_item_ids" if why else "validated_item_ids"].append(it.item_id)
                    if why:
                        job["failed_slots"].append(cell["cell_id"])
                        job.setdefault("reject_reasons", {})[str(cell["cell_id"])] = [why]
                    job["done_slots"] += 1
                svc.store.save_job(job)

        with ThreadPoolExecutor(max_workers=max(1, min(len(groups), svc.settings.max_workers))) as pool:
            list(pool.map(work, list(groups)))
        job["status"] = "done"
    except Exception as e:  # the job record is the only place a background failure surfaces
        log.exception("generation job %s failed", job["job_id"])
        job["status"], job["error"] = "failed", f"{type(e).__name__}: {e}"
    job["finished_at"] = now()
    job["llm_usage"] = svc._llm.usage.as_dict() if svc._llm else {}
    svc.store.save_job(job)
