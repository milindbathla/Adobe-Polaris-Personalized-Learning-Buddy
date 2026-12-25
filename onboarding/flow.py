"""The onboarding state machine (onboarding/DESIGN.md section 2).

State is never edited directly: it is rebuilt by replaying the live answers in order (``replay``). Editing an
answer therefore re-derives everything after it, and an answer whose question no longer applies (its ``when`` fails)
is simply ignored. Handlers are deterministic given the KB, so a replay gives the same state.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Callable, Optional

from . import assess as A
from . import config as C
from . import goals as G
from . import gradesheet as GS
from . import resume as RS
from .models import NONE, NOT_SURE, OTHER, SKIP, Answer, AnswerIn, Question

from .questions import Ctx, current_terms, diag_plan, labels_of, parse_number, programme_label, render, spec

ENGINE_TERM = GS.ENGINE_TERM


def initial_state() -> dict[str, Any]:
    return {"consent": {}, "profile": {}, "ledger": {}, "extraction": {}, "goal": {"round": 0}, "constraints": {},
            "skills": {}, "diagnostic": {"status": "not_started", "attempts": []}, "missing_inputs": [],
            "assumptions_and_conflicts": [], "notes": []}


# ---------------------------------------------------------------- conditions
def _get(state: dict[str, Any], path: str) -> Any:
    cur: Any = state
    for p in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
    return cur


def holds(conds: list[dict[str, Any]] | None, state: dict[str, Any], answers: dict[str, Answer]) -> bool:
    for cond in conds or []:
        if not _holds(cond, state, answers):
            return False
    return True


def _holds(cond: dict[str, Any], state: dict[str, Any], answers: dict[str, Answer]) -> bool:
    if "not" in cond:
        return not _holds(cond["not"], state, answers)
    if "answer" in cond:
        a = answers.get(cond["answer"])
        return a is not None and bool(set(a.selected) & set(cond["in"]))
    if "answered" in cond:
        return cond["answered"] in answers
    if "state" in cond:
        return _get(state, cond["state"]) in cond["in"]
    if "state_set" in cond:
        v = _get(state, cond["state_set"])
        return v not in (None, "", [], {})
    raise ValueError(f"unknown condition {cond}")


def applicable(qid: str, state: dict[str, Any], answers: dict[str, Answer]) -> bool:
    q = spec(qid)
    if q is None:
        return False
    if q.get("dynamic") == "confidence":
        return qid.split(":", 1)[1] in ((state.get("skills") or {}).get("known") or [])
    if q.get("dynamic") == "diag":
        return (state.get("diagnostic") or {}).get("status") == "running"
    if q.get("dynamic") == "basket":
        return (state.get("ledger") or {}).get("source") != "gradesheet"
    return holds(q.get("when"), state, answers)


# ---------------------------------------------------------------- next question
def next_question(ctx: Ctx, answers: dict[str, Answer]) -> Optional[Question]:
    for q in C.flow()["questions"]:
        if q["id"] not in answers and holds(q.get("when"), ctx.state, answers):
            return render(ctx, q)
        if q["id"] == "skills_known" and q["id"] in answers:
            for sid in (ctx.state.get("skills") or {}).get("known") or []:
                qid = f"skill_confidence:{sid}"
                if qid not in answers:
                    return render(ctx, spec(qid))
        if q["id"] == "diagnostic_offer" and q["id"] in answers:
            item = next_diag_item(ctx)
            if item:
                return render(ctx, spec(f"diag:{item}"))
    return None


def h_basket(ctx: Ctx, a: Answer) -> None:
    _, typ, sem, _i = a.question_id.split(":")
    picks = ctx.state["ledger"].setdefault("basket_picks", {})
    code = a.picks[0] if a.picks else None
    if not code and a.other_text:
        m = re.search(r"\b([A-Z]{2,4}\s?\d{3}[A-Z]?)\b", a.other_text.upper())
        code = m.group(1).replace(" ", "") if m else None
    picks[a.question_id] = {"type": typ, "semester": int(sem), "code": code, "text": a.other_text or None}


def next_diag_item(ctx: Ctx) -> Optional[str]:
    """Adaptive, bounded: rotate over the selected skills; after a correct answer prefer a harder item of that skill,
    after a wrong one an easier one. Stops at the global question cap or when the bank runs out. Skipped questions
    count towards the cap: the student is shown at most question_limit questions, however many they skip."""
    d = ctx.state.get("diagnostic") or {}
    if d.get("status") != "running":
        return None
    attempts = d.get("attempts") or []
    if len(attempts) + len(d.get("skipped_items") or []) >= ctx.cfg["diagnostic"]["question_limit"]:
        return None
    diag_plan(ctx)
    items = ctx.cache.get("diag_items") or []
    used = {a["item_id"] for a in attempts} | set(d.get("skipped_items") or [])
    sel = d.get("selected_skill_ids") or []
    if not sel:
        return None
    counts = {s: sum(1 for a in attempts if a["skill_id"] == s) for s in sel}
    for s in sorted(sel, key=lambda s: (counts[s], sel.index(s))):  # keep coverage across skills
        pool = [i for i in items if i["skill_primary"] == s and i["item_id"] not in used]
        if not pool:
            continue
        last = next((a for a in reversed(attempts) if a["skill_id"] == s), None)
        if last is None:
            pool.sort(key=lambda i: (abs(i["bloom_level"] - 3), i["item_id"]))  # start near medium
        elif last["correct"]:
            pool.sort(key=lambda i: (i["bloom_level"] <= last["bloom_level"], i["bloom_level"], i["item_id"]))
        else:
            pool.sort(key=lambda i: (i["bloom_level"] >= last["bloom_level"], -i["bloom_level"], i["item_id"]))
        return pool[0]["item_id"]
    return None


# ---------------------------------------------------------------- validation
class AnswerError(ValueError):
    pass


# Confirm screens whose "fix" choice is only meaningful with the correction typed in: without it the rejected
# extraction used to be marked confirmed (onboarding issue ONB-02).
CORRECTABLE = {"gradesheet_confirm": "type the wrong or missing rows as CODE GRADE TERM, one per line",
               "resume_confirm": "type what is wrong or missing, one item per line"}
# A bare yes to "any weeks you can't study?" names no weeks, so the scheduler could not use it (ONB-07).
_BARE_YES = {"yes", "y", "yeah", "yep", "yup", "ok", "okay", "sure", "true", "haan", "ha"}


def to_answer(q: Question, a: AnswerIn) -> Answer:
    if a.question_id != q.id:
        raise AnswerError(f"this screen asks {q.id}, not {a.question_id}")
    sel = list(dict.fromkeys(a.selected))
    flags = []
    for v, f in ((NONE, "none"), (NOT_SURE, "not_sure"), (SKIP, "skipped")):
        if v in sel:
            flags.append(f)
    if q.kind in ("single", "multi", "scale", "confirm"):
        allowed = q.choice_values()
        bad = [s for s in sel if s not in allowed]
        if bad:
            raise AnswerError(f"not an option here: {', '.join(bad)}")
        if not sel:
            raise AnswerError("choose an option")
        if q.kind != "multi" and len(sel) != 1:
            raise AnswerError("choose exactly one option")
        if q.kind == "multi":
            if flags and len(sel) > 1:
                raise AnswerError("'None', 'Not sure' and 'Skip' cannot be combined with other choices")
            picks = [s for s in sel if s not in (OTHER, NONE, NOT_SURE, SKIP)]
            if q.max_select and len(picks) + (1 if OTHER in sel else 0) > q.max_select:
                raise AnswerError(f"choose at most {q.max_select}")
        if OTHER in sel and not a.other_text:
            raise AnswerError("type your answer for 'Other'")
        if q.id in CORRECTABLE and "fix" in sel and not (a.other_text or "").strip():
            raise AnswerError(f"to correct it, {CORRECTABLE[q.id]}")
    elif q.kind in ("text", "number"):
        if not flags:
            if a.value is None or (isinstance(a.value, str) and not a.value.strip()):
                raise AnswerError("an answer is needed, or choose skip / not sure where offered")
            if q.id == "blackouts" and str(a.value).strip().lower().strip(".!") in _BARE_YES:
                raise AnswerError("which weeks or dates? For example: 'Nov 20-30 end-semester exams' or "
                                  "'Dec 1-7 travel'. Choose None if there are none")
            if q.kind == "number":
                try:
                    v = float(a.value)
                except (TypeError, ValueError):
                    raise AnswerError("a number is needed") from None
                if (q.min is not None and v < q.min) or (q.max is not None and v > q.max):
                    raise AnswerError(f"between {q.min:g} and {q.max:g}")
        elif any(s not in q.choice_values() for s in sel):
            raise AnswerError("not an option here")
    elif q.kind == "upload":
        if not flags and not a.value:
            raise AnswerError("upload the file through the upload endpoint, or skip")
    return Answer(question_id=q.id, selected=sel, other_text=a.other_text if OTHER in sel or q.kind == "confirm"
                  else None, value=a.value, flags=flags)


# ---------------------------------------------------------------- handlers
def _missing(state: dict[str, Any], what: str) -> None:
    if what not in state["missing_inputs"]:
        state["missing_inputs"].append(what)


def _choice_block(qid: str, a: Answer) -> dict[str, Any]:
    return {"picks": a.picks, "labels": labels_of(qid, a.picks), "other": a.other_text, "flags": a.flags}


def h_consent(ctx: Ctx, a: Answer) -> None:
    ctx.state["consent"] = {"uploads": "yes" in a.selected, "at": ctx.now.isoformat(timespec="seconds")}


def h_programme(ctx: Ctx, a: Answer) -> None:
    if a.picks:
        ctx.state["profile"]["programme_id"] = a.picks[0]
        return
    if a.other_text:
        # compare against the plain name: the template prefix ("Template for the BT program in") otherwise
        # dominates the score and "Electrical Engineering" lands on Chemical Engineering
        row = ctx.conn.execute(
            "SELECT id, name, similarity(lower(regexp_replace(name, %s, '', 'i')), lower(%s)) AS s FROM kb.programme "
            "WHERE invalid_at IS NULL ORDER BY s DESC LIMIT 1",
            (r"template for (the )?(bt|bs) program(me)? in\s+", a.other_text)).fetchone()
        ctx.resolved[a.question_id] = {"match": dict(row) if row else None}
        ctx.state["profile"]["programme_custom"] = a.other_text
        if row and row["s"] >= 0.45:
            # never assign on similarity alone: "Mechanical Engineering" scores 0.66 against Chemical Engineering,
            # and a wrong programme means a wrong curriculum (ONB-08). The student confirms the suggestion.
            ctx.state["profile"]["programme_suggestion"] = {"id": row["id"], "name": programme_label(row["name"]),
                                                            "score": round(float(row["s"]), 3)}
            return
    _missing(ctx.state, "programme (not in the catalogue)")


def h_programme_confirm(ctx: Ctx, a: Answer) -> None:
    prof = ctx.state["profile"]
    sug = prof.get("programme_suggestion") or {}
    if a.picks and a.picks[0] == "yes" and sug.get("id"):
        prof["programme_id"] = sug["id"]
        return
    _missing(ctx.state, "programme (not in the catalogue)")


def h_year(ctx: Ctx, a: Answer) -> None:
    v = parse_number(a.picks[0] if a.picks else a.other_text)
    if v is not None and 1 <= v <= 10:
        ctx.state["profile"]["current_year"] = int(v)
    else:
        _missing(ctx.state, "year of study")


def h_term(ctx: Ctx, a: Answer) -> None:
    t = a.picks[0] if a.picks else (a.other_text or "")
    m = ENGINE_TERM.search(t) or GS.AY_TERM.search(t)
    if a.picks:
        ctx.state["profile"]["current_term"] = t
    elif m:
        ctx.state["profile"]["current_term"] = GS._term_from(t, ctx.state["assumptions_and_conflicts"]) or t
    else:
        ctx.state["profile"]["current_term"] = current_terms(ctx.now)[0]
        ctx.state["assumptions_and_conflicts"].append(f"term '{t}' not understood; assumed the running term")


def _set_ledger(ctx: Ctx, ext: dict[str, Any], source: str, confirmed: bool) -> None:
    led = ctx.state["ledger"]
    led.update({"courses": ext.get("courses", []), "source": source, "confirmed": confirmed,
                "pending_references": ext.get("pending_references", [])})
    if ext.get("cpi") is not None:
        led["cpi"] = ext["cpi"]
    if ext.get("spi"):
        led["spi"] = ext["spi"]


def h_gradesheet_upload(ctx: Ctx, a: Answer) -> None:
    if "skipped" in a.flags or not a.value:
        _missing(ctx.state, "gradesheet")
        return
    up = ctx.conn.execute("SELECT status, extraction FROM onboarding.upload WHERE upload_id = %s",
                          (a.value,)).fetchone()
    if up is None or up["status"] != "extracted":
        _missing(ctx.state, "gradesheet (unreadable)")
        return
    ctx.state["extraction"]["gradesheet"] = up["extraction"]
    _set_ledger(ctx, up["extraction"], "gradesheet", False)


def _parse_rows(ctx: Ctx, text: str) -> dict[str, Any]:
    ext = GS.parse_lines([ln for ln in text.splitlines() if ln.strip()], ctx.cfg["evidence"]["grade_scale"])
    ext = GS.check_catalogue(ctx.conn, ext)
    _past_ungraded_completed(ext, (ctx.state.get("profile") or {}).get("current_term"))
    return ext.model_dump()


def _past_ungraded_completed(ext: Any, current_term: Optional[str]) -> None:
    """A typed row with no grade in a term before the running one was passed, its grade just not given (DESIGN.md
    section 4: a missing grade is null, not a failure). parse_lines reads every ungraded row as "being taken now",
    which put finished first-year courses into current_courses. Only engine-labelled terms are compared; a row whose
    term is unknown keeps the parser's reading."""
    from recommendation_system.src.terms import term_key
    try:
        now = term_key(current_term) if current_term else None
    except ValueError:
        now = None
    if now is None:
        return
    for r in ext.courses:
        if r.status != "current" or r.grade is not None or not r.term:
            continue
        try:
            past = term_key(r.term) < now
        except ValueError:
            continue
        if past:
            r.status = "completed"
            ext.warnings.append(f"{r.code} ({r.term}): no grade given for a past term; recorded as completed, "
                                "grade unknown")


# "REMOVE CHE211 2024-ODD": a row the sheet reader got wrong; with no term, every row of that code
REMOVE_LINE = re.compile(r"\s*remove\s+([A-Z]{2,4})\s?(\d{3}[A-Z]?)(?:\s+(\S+))?\s*$", re.I)


def _remove_rows(led: dict[str, Any], lines: list[str]) -> int:
    drop = [(m.group(1).upper() + m.group(2).upper(), (m.group(3) or "").upper())
            for m in map(REMOVE_LINE.match, lines) if m]
    kept = [r for r in led.get("courses", [])
            if not any(code in (r["code"], r.get("sheet_code")) and term in ("", r.get("term", ""))
                       for code, term in drop)]
    removed = len(led.get("courses", [])) - len(kept)
    led["courses"] = kept
    return removed


def has_course_correction(ctx: Ctx, text: str) -> bool:
    """Whether typed text corrects anything the gradesheet reader can use: a row, a removal or a CPI."""
    lines = text.splitlines()
    if any(REMOVE_LINE.match(ln) for ln in lines):
        return True
    fix = _parse_rows(ctx, "\n".join(lines))
    return bool(fix["courses"]) or fix.get("cpi") is not None


def carry_corrections(earlier: str, new: str) -> str:
    """Only the latest answer to a question is kept, so it holds the earlier typed corrections too. A course removed
    now drops the lines typed for it before: removals are applied first and would not reach them."""
    gone = [(m.group(1), m.group(2)) for m in map(REMOVE_LINE.match, new.splitlines()) if m]
    kept = [ln for ln in earlier.splitlines() if REMOVE_LINE.match(ln)
            or not any(re.search(rf"\b{dept}\s?{num}\b", ln, re.I) for dept, num in gone)]
    return "\n".join(kept + new.splitlines())


def h_gradesheet_confirm(ctx: Ctx, a: Answer) -> None:
    """``other_text`` holds every correction typed on this screen so far (the service carries earlier ones into
    the next answer), so one live answer rebuilds the corrected ledger. Only "confirm" confirms it: "fix" applies
    the correction and asks again, so the student sees and approves the revised rows (ONB-02)."""
    led = ctx.state["ledger"]
    if a.other_text:
        lines = a.other_text.splitlines()
        # removals first, so a course can be removed and typed again; they are never read as course rows
        removed = _remove_rows(led, lines)
        fix = _parse_rows(ctx, "\n".join(ln for ln in lines if not ln.lstrip().lower().startswith("remove ")))
        for r in fix["courses"]:
            r["typed"] = True  # a typed correction is self-declared, not grade evidence (commit.py)
        rows = {(r["code"], r.get("term", "")): r for r in led.get("courses", [])}
        by_code = {r["code"]: k for k, r in rows.items()}
        for r in fix["courses"]:
            k = by_code.get(r["code"]) if not r.get("term") else (r["code"], r["term"])
            if k in rows:
                old = rows.pop(k)
                r["term"] = r.get("term") or old.get("term", "")
            rows[(r["code"], r.get("term", ""))] = r
        led["courses"] = list(rows.values())
        led["pending_references"] = sorted({r["code"] for r in led["courses"] if r.get("in_catalogue") is False})
        led["corrections"] = len(fix["courses"]) + removed
        if fix.get("cpi") is not None:
            led["cpi"] = fix["cpi"]
    led["confirmed"] = "confirm" in a.selected
    if "fix" in a.selected:
        ctx.reask.add(a.question_id)


def h_manual_courses(ctx: Ctx, a: Answer) -> None:
    if a.flags or not a.value:
        _missing(ctx.state, "course ledger")
        return
    _set_ledger(ctx, _parse_rows(ctx, str(a.value)), "manual", True)


def h_cpi(ctx: Ctx, a: Answer) -> None:
    if a.flags:
        _missing(ctx.state, "CPI")
        return
    ctx.state["ledger"]["cpi"] = float(a.value)


def h_resume_upload(ctx: Ctx, a: Answer) -> None:
    if "skipped" in a.flags or not a.value:
        return
    up = ctx.conn.execute("SELECT status, extraction FROM onboarding.upload WHERE upload_id = %s",
                          (a.value,)).fetchone()
    if up and up["status"] == "extracted":
        ctx.state["extraction"]["resume"] = up["extraction"]


def h_resume_confirm(ctx: Ctx, a: Answer) -> None:
    """As for the gradesheet: typed text is added (self-declared) and the revised list is shown again until the
    student confirms it. Replacing or removing parsed items is not supported yet; the prompt says so."""
    res = ctx.state["extraction"].get("resume") or {}
    if a.other_text:
        add = RS.parse(ctx.conn, [ln for ln in a.other_text.splitlines() if ln.strip()]).model_dump()
        for it in add["items"]:
            it["typed"] = True
        res["items"] = (res.get("items") or []) + add["items"]
        have = {s["concept_ref"] for s in res.get("skills") or []}
        res["skills"] = (res.get("skills") or []) + [s for s in add["skills"] if s["concept_ref"] not in have]
        res["corrections"] = len(add["items"])
    res["confirmed"] = "confirm" in a.selected
    ctx.state["extraction"]["resume"] = res
    if "fix" in a.selected:
        ctx.reask.add(a.question_id)


def h_activities(ctx: Ctx, a: Answer) -> None:
    ctx.state["activities"] = _choice_block(a.question_id, a)


def h_interests(ctx: Ctx, a: Answer) -> None:
    ctx.state["interests"] = _choice_block(a.question_id, a)


def h_goal_mode(ctx: Ctx, a: Answer) -> None:
    g = ctx.state["goal"]
    mode = a.picks[0]
    g["path"] = mode
    if mode == "rough":
        g["resolution"] = "category"


def _resolve_text(ctx: Ctx, text: str, qid: str) -> None:
    g = ctx.state["goal"]
    g["round"] = g.get("round", 0) + 1
    g.setdefault("original_text", text)
    g.setdefault("texts", []).append(text)
    res = G.resolve(ctx.conn, text, ctx.cfg)
    ctx.resolved[qid] = {"status": res["status"], "candidates": [
        {k: c[k] for k in ("concept_ref", "goal_id", "name", "score")} for c in res["candidates"]]}
    if res["status"] == "none" or g["round"] > ctx.cfg["resolve"]["clarification_rounds"]:
        g["resolution"] = "category"
        g["candidates"] = res["candidates"]
        return
    g["resolution"] = res["status"]
    g["candidates"] = res["candidates"]


def _accept(ctx: Ctx, ref: str, via: str) -> bool:
    row = ctx.conn.execute("SELECT concept_ref, engine_id, label, kind FROM kb.concept WHERE concept_ref = %s "
                           "AND (detail ->> 'engine_goal')::boolean IS TRUE", (ref,)).fetchone()
    if row is None:
        return False
    ctx.state["goal"]["accepted"] = {"concept_ref": row["concept_ref"], "goal_id": row["engine_id"],
                                     "name": row["label"], "kind": row["kind"], "via": via}
    ctx.state["goal"]["resolution"] = "resolved"
    return True


def h_goal_text(ctx: Ctx, a: Answer) -> None:
    _resolve_text(ctx, str(a.value), a.question_id)


def h_goal_confirm(ctx: Ctx, a: Answer) -> None:
    g = ctx.state["goal"]
    if a.picks and a.picks[0] != "no":
        _accept(ctx, a.picks[0], "confirmed")
    elif a.other_text:
        _resolve_text(ctx, a.other_text, a.question_id)
    else:
        rest = (g.get("candidates") or [])[1:]
        g["candidates"] = rest
        g["resolution"] = "ambiguous" if rest else "category"


def h_goal_candidates(ctx: Ctx, a: Answer) -> None:
    g = ctx.state["goal"]
    if a.picks:
        _accept(ctx, a.picks[0], "chosen from candidates")
    elif a.other_text:
        _resolve_text(ctx, a.other_text, a.question_id)
        if g.get("resolution") == "ambiguous":  # a new set of candidates: ask again with them
            ctx.reask.add(a.question_id)
    else:
        g["resolution"] = "category"


def h_goal_category(ctx: Ctx, a: Answer) -> None:
    g = ctx.state["goal"]
    if "not_sure" in a.flags:
        g["path"] = "dont_know"
        g["resolution"] = "exploring"
        return
    g["category"] = a.picks[0] if a.picks else "other"
    if a.other_text:
        g["category_details"] = {**(g.get("category_details") or {}), "goal_category": {"other": a.other_text}}
    g["resolution"] = "category_details"
    if g.get("path") == "know":
        g["path"] = "category"


def h_category_detail(ctx: Ctx, a: Answer) -> None:
    g = ctx.state["goal"]
    det = g.setdefault("category_details", {})
    det[a.question_id] = {"pick": a.picks[0] if a.picks else None, "label": labels_of(a.question_id, a.picks)[0]
                          if a.picks else None, "other": a.other_text, "flags": a.flags}
    # The role list is made of goals: picking one is choosing the goal, so it is not asked again as a suggestion.
    if a.question_id in _ROLE_QUESTIONS and a.picks:
        _accept(ctx, a.picks[0], "chosen as the role")


# category questions whose options are goals (options_from: category_roles in flow.yaml)
_ROLE_QUESTIONS = {"job_role", "hs_field", "biz_domain", "exam_name", "passion_field"}


def h_dk_skills(ctx: Ctx, a: Answer) -> None:
    known = A.engine_skills(ctx.kb)
    ctx.state["dk_skills"] = {"picks": a.picks, "labels": [known[s].name if s in known else s for s in a.picks],
                              "other": a.other_text, "flags": a.flags}


def h_professions(ctx: Ctx, a: Answer) -> None:
    ctx.state["goal"]["professions"] = {"picks": a.picks, "other": a.other_text, "flags": a.flags}


def h_hours(ctx: Ctx, a: Answer) -> None:
    v = parse_number(a.picks[0] if a.picks else a.other_text)
    # 0-80 h/week, as the chat's PREF.update allows; "200 hours" was stored as is (S1 simulation)
    if v is None or v < 0 or v > 80:
        _missing(ctx.state, "weekly hours" if v is None or v < 0 else "weekly hours (more than 80 a week)")
        ctx.state["constraints"]["hours_per_week"] = None
    else:
        ctx.state["constraints"]["hours_per_week"] = v
    if a.other_text and v is not None and 0 <= v <= 80:
        # "19 hours a week in total: 6 for SDE and 13 for game development": the split is asked again once the
        # goals are known (goal_hours); keep the words so that question can be pre-filled
        ctx.state["constraints"]["hours_text"] = a.other_text


def h_credit_cap(ctx: Ctx, a: Answer) -> None:
    # the student's own cap; the official permitted range is the rulebook's, kept separate (skill file section 8)
    ctx.state["constraints"]["credit_cap_preferred"] = None if a.flags else float(a.value)


def h_formats(ctx: Ctx, a: Answer) -> None:
    ctx.state["constraints"]["formats"] = {"ranked": a.picks, "other": a.other_text, "flags": a.flags}


def h_excluded_subjects(ctx: Ctx, a: Answer) -> None:
    """Subjects the student never wants recommended -> preferences.excluded_subjects (the recommender's
    student_policy). Typed words go through the configured aliases ("maths" -> mathematics); words matching no
    configured subject are kept as an assumption note, never guessed."""
    from recommendation_system.src.student_policy import subject_aliases
    al = subject_aliases()
    names = [p for p in a.picks if p in set(al.values())]
    if a.other_text:
        t = a.other_text.lower()
        hits = sorted({name for w, name in al.items() if re.search(rf"\b{re.escape(w)}\b", t)})
        names += [h for h in hits if h not in names]
        if not hits:
            ctx.state["assumptions_and_conflicts"].append(
                f"subject to exclude not recognised, kept as typed: {a.other_text!r}")
    ctx.state["constraints"]["excluded_subjects"] = names
    ctx.state["constraints"]["excluded_subjects_text"] = a.other_text


def h_goal_hours(ctx: Ctx, a: Answer) -> None:
    """preferences.goal_hours over the goals accepted so far. The value is structured ({goal id: hours per week}):
    whoever asks the question reads the student's words and fills it in; words alone are kept as text, not guessed at."""
    con = ctx.state["constraints"]
    con.pop("goal_hours", None)
    if a.flags or not a.value:
        return
    con["goal_hours_text"] = str(a.value)
    hours = {str(k): float(v) for k, v in a.value.items()} if isinstance(a.value, dict) else {}
    if hours:
        con["goal_hours"] = hours
        total = con.get("hours_per_week")
        if total is not None and sum(hours.values()) > float(total) + 1e-9:
            ctx.state["assumptions_and_conflicts"].append(
                f"hours per goal add up to {sum(hours.values()):g}, more than the {total:g} h/week given; the planner "
                "scales them down to the free time")
    else:
        _missing(ctx.state, "hours per goal (not given as numbers per goal)")


def h_blackouts(ctx: Ctx, a: Answer) -> None:
    ctx.state["constraints"]["blackouts_text"] = None if a.flags else str(a.value)


def h_goal_choice(ctx: Ctx, a: Answer) -> None:
    g = ctx.state["goal"]
    if a.picks and a.picks[0] == "explore":
        g["path"] = "explore"
        g.pop("accepted", None)
        g["resolution"] = "exploring"
        return
    if a.picks:
        if not _accept(ctx, a.picks[0], g.get("accepted", {}).get("via") or "chosen from suggestions"):
            ctx.reask.add(a.question_id)
        return
    if a.other_text:
        res = G.resolve(ctx.conn, a.other_text, ctx.cfg)
        ctx.resolved[a.question_id] = {"status": res["status"], "candidates": [
            {k: c[k] for k in ("concept_ref", "goal_id", "name", "score")} for c in res["candidates"]]}
        if res["status"] == "confident":
            _accept(ctx, res["candidates"][0]["concept_ref"], "typed under goal suggestions")
        else:  # show suggestions for the new words and ask again
            g["suggest_text"] = a.other_text
            g.pop("accepted", None)
            ctx.reask.add(a.question_id)


def h_goal_secondary(ctx: Ctx, a: Answer) -> None:
    """One or more goals beside the main one (a student can aim for a placement and also build game design and
    editing skills). ``secondaries`` holds them all in the order picked; ``secondary`` stays the first, for readers
    that know only one."""
    g = ctx.state["goal"]
    g.pop("secondary", None)
    g.pop("secondaries", None)
    acc = (g.get("accepted") or {}).get("concept_ref")
    picks = [p for p in a.picks if p != acc]
    if a.other_text:  # typed ("video editing"): the best goal by name, career or its own topics
        best = G.rank_goals(ctx.conn, a.other_text, top_n=3, via_topics=True)
        ctx.resolved[a.question_id] = {"other": a.other_text, "candidates": [
            {k: x[k] for k in ("concept_ref", "goal_id", "name", "score")} for x in best]}
        if best and best[0]["concept_ref"] != acc and best[0]["concept_ref"] not in picks:
            picks.append(best[0]["concept_ref"])
    if picks:
        rows = {r["concept_ref"]: r for r in ctx.conn.execute(
            "SELECT concept_ref, engine_id, label, kind FROM kb.concept WHERE concept_ref = ANY(%s)", (picks,))}
        out = [{"concept_ref": rows[p]["concept_ref"], "goal_id": rows[p]["engine_id"], "name": rows[p]["label"],
                "kind": rows[p]["kind"]} for p in picks if p in rows]
        if out:
            g["secondaries"] = out
            g["secondary"] = out[0]


def h_target_window(ctx: Ctx, a: Answer) -> None:
    ctx.state["goal"]["target_window"] = a.picks[0] if a.picks else None  # unknown stays unknown


def h_commitment(ctx: Ctx, a: Answer) -> None:
    ctx.state["goal"]["commitment"] = a.picks[0]


def h_skills_known(ctx: Ctx, a: Answer) -> None:
    s = ctx.state["skills"]
    s["known"] = a.picks
    s["flags"] = a.flags
    s["confidence"] = {k: v for k, v in (s.get("confidence") or {}).items() if k in a.picks}


def h_skill_confidence(ctx: Ctx, a: Answer) -> None:
    sid = a.question_id.split(":", 1)[1]
    conf = ctx.state["skills"].setdefault("confidence", {})
    if a.picks:
        conf[sid] = float(a.picks[0])
    else:
        conf.pop(sid, None)


def h_diagnostic_offer(ctx: Ctx, a: Answer) -> None:
    d = ctx.state["diagnostic"]
    plan = diag_plan(ctx)
    d.update({"selected_skill_ids": plan["selected_skill_ids"], "selection_reasons": plan["selection_reasons"],
              "question_limit": plan["question_limit"], "bank_items": plan["bank_items"]})
    if a.picks[0] != "yes":
        d["status"] = "skipped" if a.picks[0] == "no" else "deferred"
    elif not plan["bank_items"]:
        d["status"] = "unavailable"
    else:
        d["status"] = "running"


def h_diag(ctx: Ctx, a: Answer) -> None:
    d = ctx.state["diagnostic"]
    item_id = a.question_id.split(":", 1)[1]
    row = ctx.conn.execute("SELECT skill_primary, bloom_level, format, doc FROM assessment.item WHERE item_id = %s",
                           (item_id,)).fetchone()
    if row is None:
        return
    if "skipped" in a.flags:
        d.setdefault("skipped_items", []).append(item_id)  # "I don't know" is recorded, not scored as wrong
    else:
        correct = grade_item(row["doc"], row["format"], a)
        d["attempts"].append({"item_id": item_id, "skill_id": row["skill_primary"], "bloom_level": row["bloom_level"],
                              "format": row["format"], "correct": correct})
    if next_diag_item(ctx) is None:
        d["status"] = "completed"


def grade_item(doc: dict[str, Any], fmt: str, a: Answer) -> bool:
    key = doc.get("answer_key")
    if (fmt or "").lower().startswith("mcq"):
        pick = a.picks[0] if a.picks else None
        opt = next((o for o in doc.get("options") or [] if str(o.get("option_id")) == pick), None)
        if opt is not None and "correct" in opt:
            return bool(opt["correct"])
        return pick is not None and str(key) == pick
    v = parse_number(str(a.value if a.value is not None else (a.other_text or "")))
    if v is None or not isinstance(key, dict) or "value" not in key:
        return False
    tol = float(key.get("tolerance") or 0) or abs(float(key["value"])) * 0.01
    return abs(v - float(key["value"])) <= tol


def h_review(ctx: Ctx, a: Answer) -> None:
    ctx.state["review"] = {"decision": a.picks[0] if a.picks else "other", "note": a.other_text}
    if ctx.state["review"]["decision"] != "build":
        ctx.reask.add(a.question_id)  # "change something" is not the end: the review stays until they build


HANDLERS: dict[str, Callable[[Ctx, Answer], None]] = {
    "consent_uploads": h_consent, "programme": h_programme, "programme_confirm": h_programme_confirm, "year_of_study": h_year, "current_term": h_term,
    "gradesheet_upload": h_gradesheet_upload, "gradesheet_confirm": h_gradesheet_confirm,
    "manual_courses": h_manual_courses, "cpi": h_cpi, "resume_upload": h_resume_upload,
    "resume_confirm": h_resume_confirm, "activities": h_activities, "interests": h_interests,
    "goal_mode": h_goal_mode, "goal_text": h_goal_text, "goal_confirm": h_goal_confirm,
    "goal_candidates": h_goal_candidates, "goal_category": h_goal_category,
    "job_role": h_category_detail, "job_company_type": h_category_detail, "job_income": h_category_detail,
    "hs_degree": h_category_detail, "hs_field": h_category_detail, "hs_region": h_category_detail,
    "biz_domain": h_category_detail, "exam_name": h_category_detail, "passion_field": h_category_detail,
    "dk_skills": h_dk_skills, "professions": h_professions, "hours_per_week": h_hours, "credit_cap": h_credit_cap,
    "formats": h_formats, "blackouts": h_blackouts, "goal_choice": h_goal_choice,
    "goal_secondary": h_goal_secondary, "goal_hours": h_goal_hours, "excluded_subjects": h_excluded_subjects,
    "target_window": h_target_window, "commitment": h_commitment,
    "skills_known": h_skills_known, "diagnostic_offer": h_diagnostic_offer, "review": h_review,
}


def handler_for(qid: str) -> Optional[Callable[[Ctx, Answer], None]]:
    if qid.startswith("skill_confidence:"):
        return h_skill_confidence
    if qid.startswith("diag:"):
        return h_diag
    if qid.startswith("basket:"):
        return h_basket
    return HANDLERS.get(qid)


def apply(ctx: Ctx, a: Answer) -> None:
    h = handler_for(a.question_id)
    if h is not None:
        h(ctx, a)
    # derived caches depend on state: drop them after every answer
    for k in ("claims", "suggestions", "interest_scores", "diag_plan", "diag_items"):
        ctx.cache.pop(k, None)


def replay(ctx: Ctx, answers: list[Answer]) -> dict[str, Answer]:
    """Rebuild ctx.state from scratch. Returns the answers that applied (by question id)."""
    ctx.state.clear()
    ctx.state.update(initial_state())
    ctx.cache.clear()
    used: dict[str, Answer] = {}
    for a in answers:
        if not applicable(a.question_id, ctx.state, used):
            continue
        used[a.question_id] = a
        ctx.reask.discard(a.question_id)
        apply(ctx, a)
        if a.question_id in ctx.reask:
            # free text that did not resolve: its effect stays in the state (new candidates / suggestions) and the
            # question is asked again with them; the next answer replaces this one
            used.pop(a.question_id)
    return used


# ---------------------------------------------------------------- report and handoff
def report(ctx: Ctx) -> dict[str, Any]:
    """The assess.v1 document (skill file section 13), from the current state."""
    st = ctx.state
    g = st.get("goal") or {}
    acc = g.get("accepted") or {}
    cl = A.build_claims(ctx.conn, ctx.session_id, st, ctx.kb, ctx.cfg)
    model = A.requirement_model(ctx.kb, acc["goal_id"], ctx.cfg) if acc else \
        {"weight_set_id": None, "weight_set_version": None, "weight_status": "unavailable", "outcomes": []}
    outs = A.assess_outcomes(model, cl)
    ready = A.readiness(outs, ctx.cfg)
    lim = ctx.cfg["requirements"]["priority_skill_limit"]
    diag = st.get("diagnostic") or {}
    missing = list(st.get("missing_inputs") or [])
    if not acc:
        missing.append("goal (exploration profile)")
    verification = [{"skill_id": o["skill_id"], "reason": f"{o['evidence_label']} evidence only"}
                    for o in outs if o["evidence_label"] in ("unknown", "self_declared")][:lim]
    led = st.get("ledger") or {}
    doc = {
        "schema_version": "assess.v1",
        "assessment_id": f"asm_{ctx.session_id}",
        "assessment_version": None,
        "status": "provisional",
        "current_screen": 7,
        "goal": {"original_text": g.get("original_text"), "catalogue_id": acc.get("goal_id"),
                 "resolved_name": acc.get("name"), "variant": acc.get("kind"),
                 "scope": g.get("category_details") or {}, "target_window": g.get("target_window"),
                 "commitment": g.get("commitment"),
                 "resolution_status": "resolved" if acc else ("exploratory" if g.get("path") in ("explore", "dont_know")
                                                              else "unresolved"),
                 "secondary": g.get("secondary"), "secondaries": g.get("secondaries") or
                 ([g["secondary"]] if g.get("secondary") else [])},
        "source_register": _sources(st),
        "profile": {**(st.get("profile") or {}), "cpi": led.get("cpi"), "interests": st.get("interests"),
                    "activities": st.get("activities")},
        "academic_ledger": led.get("courses") or [],
        "constraints_and_preferences": st.get("constraints") or {},
        "requirement_model": {"weight_set_id": model.get("weight_set_id"),
                              "weight_set_version": model.get("weight_set_version"),
                              "weight_status": model.get("weight_status"), "weight_sum": model.get("weight_sum"),
                              "outcomes": model.get("outcomes", []), "proposed_additions": []},
        "evidence_records": [c.model_dump() for c in cl],
        "outcome_assessments": outs,
        "priority_skills": outs[:lim],
        "gates": [],
        "diagnostic": {"status": diag.get("status", "not_started"),
                       "selected_skill_ids": diag.get("selected_skill_ids", []),
                       "selection_reasons": diag.get("selection_reasons", []),
                       "question_limit": ctx.cfg["diagnostic"]["question_limit"],
                       "attempts": diag.get("attempts", []),
                       "unassessed_outcomes": [o["skill_id"] for o in outs if o["attainment"] is None]},
        "resource_reviews": [],
        "readiness": ready,
        "top_priorities": A.priorities(outs),
        "skip_candidates": [o["skill_id"] for o in outs if o["evidence_label"] == "verified"
                            and (o["attainment"] or 0) >= 1.0],
        "verification_needs": verification,
        "missing_inputs": missing,
        "assumptions_and_conflicts": list(st.get("assumptions_and_conflicts") or []) + _conflicts(st),
        "config_version": f"onboarding.thresholds+flow.v{C.flow().get('version')}",
        "inputs_hash": None,
        "next_agent": "personalize",
        "handoff_conditions": _conditions(ready, diag, led),
        "limitations": ["No outbound calls: resource links were not reviewed and no question was generated.",
                        "Grade scores use a provisional grade map; readiness is a bound, not a probability.",
                        "No gates were established from the available sources."],
    }
    if g.get("secondary"):
        # by design only the main goal is assessed here (ONB-09); the second goal is kept for planning
        doc["limitations"].append(f"Only the main goal was assessed; the second goal ({g['secondary'].get('name')}) "
                                  "is saved for planning but has no readiness of its own yet.")
    return doc


def _sources(st: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    if (st.get("extraction") or {}).get("gradesheet"):
        out.append({"source_id": "gradesheet", "scope": "academic ledger", "access_status": "uploaded, redacted",
                    "authenticity": "student supplied, not verified with the institute"})
    elif (st.get("ledger") or {}).get("source") == "manual":
        out.append({"source_id": "manual_ledger", "scope": "academic ledger", "authenticity": "self-declared"})
    if (st.get("extraction") or {}).get("resume"):
        out.append({"source_id": "resume", "scope": "projects, roles, skills", "authenticity": "self-declared"})
    out.append({"source_id": "kb", "scope": "goal profiles, course -> skill map, careers", "access_status": "Postgres"})
    return out


def _conflicts(st: dict[str, Any]) -> list[str]:
    out = []
    led = st.get("ledger") or {}
    if led.get("pending_references"):
        out.append("courses not in our catalogue (kept, unresolved): " + ", ".join(led["pending_references"]))
    cap = (st.get("constraints") or {}).get("credit_cap_preferred")
    if cap is not None:
        out.append(f"preferred credit cap {cap:g} recorded; the official range comes from the rulebook at planning")
    return out


def _conditions(ready: dict[str, Any], diag: dict[str, Any], led: dict[str, Any]) -> list[str]:
    out = []
    if ready.get("below_min_coverage"):
        out.append("readiness is provisional: less than the configured share of goal weight has a score")
    if diag.get("status") in ("unavailable", "deferred", "skipped", "not_started"):
        out.append("diagnostic not run: schedule a check on the selected skills before relying on them")
    if not led.get("confirmed"):
        out.append("academic ledger not confirmed by the student")
    return out


def snapshot(state: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(state)
