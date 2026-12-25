"""Renders questions: static options from flow.yaml, dynamic ones from the KB (providers below). Every provider reads
Postgres only."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Optional

import psycopg

from . import assess as A
from . import config as C
from . import goals as G
from .models import Option, Question
from recommendation_system.src.models import earliest_semester_for, effective_course_type


@dataclass
class Ctx:
    """Everything a provider or handler may read. ``kb`` is the engine KB (``PgStore.load_kb``)."""
    session_id: str
    conn: psycopg.Connection
    kb: Any
    cfg: dict[str, Any]
    now: datetime
    state: dict[str, Any] = field(default_factory=dict)
    resolved: dict[str, dict[str, Any]] = field(default_factory=dict)  # free-text resolutions to persist
    reask: set[str] = field(default_factory=set)                       # answers to invalidate and ask again
    cache: dict[str, Any] = field(default_factory=dict)


def spec(question_id: str) -> Optional[dict[str, Any]]:
    for q in C.flow()["questions"]:
        if q["id"] == question_id:
            return q
    if question_id.startswith("skill_confidence:"):
        return {"id": question_id, "step": "skills", "kind": "scale", "prompt": "", "dynamic": "confidence"}
    if question_id.startswith("diag:"):
        return {"id": question_id, "step": "baseline", "kind": "single", "prompt": "", "dynamic": "diag"}
    if question_id.startswith("basket:"):
        return {"id": question_id, "step": "academic", "kind": "single", "prompt": "", "dynamic": "basket"}
    return None


# ---------------------------------------------------------------- helpers shared with flow.py
def current_terms(now: datetime) -> list[str]:
    """Running term first, in the engines' labels (calendar year + half, recommendation_system/src/terms.py):
    Jan-Jun is ``Y-EVEN``, Jul-Dec is ``Y-ODD``; then the next and the previous term."""
    y = now.year
    if now.month >= 7:
        return [f"{y}-ODD", f"{y + 1}-EVEN", f"{y}-EVEN"]
    return [f"{y}-EVEN", f"{y}-ODD", f"{y - 1}-ODD"]


def labels_of(question_id: str, values: list[str]) -> list[str]:
    q = spec(question_id) or {}
    lab = {o["value"]: o["label"] for o in q.get("options", []) or []}
    return [lab.get(v, v) for v in values]


def interest_text(state: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("interests", "activities", "dk_skills"):
        blk = state.get(key) or {}
        parts += blk.get("labels", []) or []
        if blk.get("other"):
            parts.append(blk["other"])
    res = (state.get("extraction") or {}).get("resume") or {}
    for it in res.get("items") or []:
        if it.get("section") in ("por", "activities", "projects", "experience"):
            parts.append(it.get("text", "")[:200])
    return ". ".join(p for p in parts if p)


def interest_goal_scores(ctx: Ctx) -> dict[str, float]:
    if "interest_scores" not in ctx.cache:
        t = interest_text(ctx.state)
        ctx.cache["interest_scores"] = {g["goal_id"]: g["score"] for g in G.rank_goals(ctx.conn, t, top_n=30,
                                                                                     via_topics=True)} if t else {}
    return ctx.cache["interest_scores"]


def claims(ctx: Ctx) -> list[Any]:
    if "claims" not in ctx.cache:
        ctx.cache["claims"] = A.build_claims(ctx.conn, ctx.session_id, ctx.state, ctx.kb, ctx.cfg)
    return ctx.cache["claims"]


def _goal_opt(g: dict[str, Any], detail: Optional[dict[str, Any]] = None) -> Option:
    return Option(value=g["concept_ref"], label=g["name"],
                  detail={"goal_id": g["goal_id"], "kind": g["kind"], "score": g.get("score"),
                          "why": g.get("why", [])[:3], **(detail or {})})


# A "<department> Core" goal is a core job in that department; it is offered only to that department's students
# (a chemical engineering student was shown EE Core and ME Core).
_CORE_GOAL = re.compile(r"^(.+?)\s+core$", re.I)
_CORE_DEPT = {"ee": "EE", "me": "ME", "aerospace": "AE", "mse": "MSE", "che": "CHE", "civil": "CE", "cse": "CSE"}


def fits_programme(ctx: Ctx, g: dict[str, Any]) -> bool:
    m = _CORE_GOAL.match(str(g.get("name") or "").strip())
    if not m:
        return True
    pid = (ctx.state.get("profile") or {}).get("programme_id") or ctx.state.get("programme_id") or ""
    own = pid.split("_", 1)[1] if "_" in pid else ""
    return _CORE_DEPT.get(m.group(1).strip().lower(), m.group(1).strip().upper()) == own


# ---------------------------------------------------------------- providers
_TEMPLATE_NOISE = re.compile(r"\btemplate for (?:the )?(?:bt|bs) program(?:me)? in\s+", re.I)


def programme_label(name: str) -> str:
    """'B.Tech in Template for the BT program in Electrical Engineering' -> 'B.Tech in Electrical Engineering'
    (the KB keeps the source title; the student sees the plain name)."""
    return _TEMPLATE_NOISE.sub("", name).strip()


def p_programmes(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    rows = ctx.conn.execute("SELECT id, name FROM kb.programme WHERE invalid_at IS NULL ORDER BY name").fetchall()
    hint = (((ctx.state.get("extraction") or {}).get("gradesheet") or {}).get("programme_hint") or "").lower()
    return [Option(value=r["id"], label=programme_label(r["name"]),
                   preselected=bool(hint) and any(w in r["name"].lower() for w in hint.split() if len(w) > 4))
            for r in rows]


def p_programme_confirm(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    sug = (ctx.state.get("profile") or {}).get("programme_suggestion") or {}
    return [Option(value="yes", label=f"Yes, it is {sug.get('name', 'that one')}", detail={"programme_id": sug.get("id"),
                   "similarity": sug.get("score")}),
            Option(value="no", label="No, my programme is not listed",
                   detail={"note": "I'll keep the name you typed. I can't build a course plan without your "
                                   "programme's curriculum, so planning will wait until it is added."})]


def p_terms(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    # running, next, previous (deliberate: between terms the student may mean either); the labels say which,
    # since "2027-ODD, 2028-EVEN, 2027-EVEN" read as an unordered list (simulation 2026-11-27, C20)
    tags = ("running now", "next", "just ended")
    return [Option(value=t, label=f"{t} ({tags[i]})", preselected=i == 0)
            for i, t in enumerate(current_terms(ctx.now))]


def p_goal_confirm(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    cands = (ctx.state.get("goal") or {}).get("candidates") or []
    if not cands:
        return [Option(value="no", label="No, something else")]
    top = cands[0]
    return [Option(value=top["concept_ref"], label=f"Yes: {top['name']}", detail={"goal_id": top["goal_id"],
                   "why": top.get("why", [])[:3]}),
            Option(value="no", label="No, something else")]


def p_goal_candidates(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    return [_goal_opt(g) for g in (ctx.state.get("goal") or {}).get("candidates") or []]


def p_category_roles(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    goal = ctx.state.get("goal") or {}
    text = " ".join(filter(None, [goal.get("original_text"), interest_text(ctx.state)]))
    return [_goal_opt(g) for g in G.category_options(ctx.conn, goal.get("category") or "job", text)
            if fits_programme(ctx, g)]


# words that say nothing about which skill it is ("Programming fundamentals" vs "Programming and algorithms")
_GENERIC = {"and", "of", "the", "for", "with", "in", "to", "fundamentals", "foundations", "foundation", "basics",
            "introduction", "principles", "skills", "skill", "design", "engineering", "applied", "advanced", "general"}


def _stems(label: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]+", label.lower()) if w not in _GENERIC and len(w) > 2}


def _distinct(label: str, taken: list[set[str]]) -> bool:
    """A new option must not share a main word with one already shown, so the list spans different skills
    instead of five variants of programming."""
    st = _stems(label)
    return bool(st) and all(not (st & t) for t in taken)


def _interest_queries(state: dict[str, Any]) -> list[str]:
    """Each interest and activity on its own, so every one of them gets a skill (a joined text is dominated by
    whichever words repeat)."""
    out: list[str] = []
    for key in ("interests", "activities"):
        blk = state.get(key) or {}
        out += [x for x in blk.get("labels", []) or [] if x]
        if blk.get("other"):
            out.append(blk["other"])
    return out


def p_skill_themes(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    known = A.engine_skills(ctx.kb)
    res = (ctx.state.get("extraction") or {}).get("resume") or {}
    cap = 10
    opts: dict[str, Option] = {}
    taken: list[set[str]] = []

    def add(sid: str, **kw: Any) -> None:
        if sid in opts or len(opts) >= cap or not _distinct(known[sid].name, taken):
            return
        opts[sid] = Option(value=sid, label=known[sid].name, **kw)
        taken.append(_stems(known[sid].name))

    for s in res.get("skills") or []:
        for sid in A.concept_skill_ids_from_ref(ctx.conn, s.get("concept_ref"), known):
            # the resume's own skills are kept even when close to each other: they are the student's evidence
            if sid not in opts:
                opts[sid] = Option(value=sid, label=known[sid].name, preselected=True,
                                   detail={"source": "resume", "matched": s.get("matched")})
                taken.append(_stems(known[sid].name))
    from . import similarity as SIM
    # round-robin over the interests: the best distinct skill for each interest, then the next best, ...
    pools = [list(SIM.match(ctx.conn, t, ["skill"], top_n=12)) for t in _interest_queries(ctx.state)]
    for rank in range(12):
        for hits in pools:
            if rank < len(hits):
                h = hits[rank]
                ids = A.concept_skill_ids_from_ref(ctx.conn, h["concept_ref"], known)
                if ids:
                    add(ids[0], detail={"source": "interests", "score": round(float(h["score"]), 3), "also": ids[1:]})
    for sid in ("sk_programming", "sk_eng_math", "sk_probability", "sk_data_science", "nc_communication",
                "nc_leadership", "sk_thermo", "sk_circuits", "sk_mechanics"):
        if sid in known:
            add(sid, detail={"source": "default"})
    return list(opts.values())


def p_professions(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    """Kinds of work for the skills just picked: the skills lead (weight in config), the interests refine. Before,
    the skills were a few words inside the whole interest text, so the list barely moved with them."""
    n = ctx.cfg["suggestions"]["professions"]
    w = float(ctx.cfg["suggestions"].get("professions_skill_weight", 0.7))
    blk = ctx.state.get("dk_skills") or {}
    skills_text = ". ".join([*(blk.get("labels") or []), *([blk["other"]] if blk.get("other") else [])])
    t = interest_text({k: v for k, v in ctx.state.items() if k != "dk_skills"})
    score: dict[str, float] = {}
    rows: dict[str, dict[str, Any]] = {}
    for text, weight in ((skills_text, w), (t, 1 - w)):
        if not text:
            continue
        for p in G.professions(ctx.conn, text, n * 4):
            rows.setdefault(p["concept_ref"], p)
            score[p["concept_ref"]] = score.get(p["concept_ref"], 0.0) + weight * p["score"]
    best = sorted(score, key=lambda r: -score[r])[:n]
    return [Option(value=r, label=rows[r]["name"], detail={"career_id": rows[r]["career_id"],
                   "score": round(score[r], 4), "why": rows[r]["why"][:3],
                   "from": "skills" if skills_text else "interests"}) for r in best]


def suggestion_list(ctx: Ctx) -> list[dict[str, Any]]:
    if "suggestions" in ctx.cache:
        return ctx.cache["suggestions"]
    goal = ctx.state.get("goal") or {}
    n = ctx.cfg["suggestions"]["goals"]
    out: list[dict[str, Any]] = []

    def extend(gs: list[dict[str, Any]]) -> None:
        for g in gs:
            if len(out) >= n:
                return
            if all(x["concept_ref"] != g["concept_ref"] for x in out) and fits_programme(ctx, g):
                out.append(g)

    if goal.get("suggest_text"):
        extend(G.rank_goals(ctx.conn, goal["suggest_text"], top_n=n))
    if goal.get("accepted"):
        extend([goal["accepted"]])
        if goal.get("original_text"):
            extend(G.rank_goals(ctx.conn, goal["original_text"], top_n=n + 1))
    path = goal.get("path")
    if path in ("rough", "category") or goal.get("category"):
        picks = [d.get("pick") for d in (goal.get("category_details") or {}).values() if d.get("pick")]
        if picks:
            rows = {r["concept_ref"]: r for r in ctx.conn.execute(
                "SELECT concept_ref, engine_id, label, kind FROM kb.concept WHERE concept_ref = ANY(%s)", (picks,))}
            extend([{"concept_ref": p, "goal_id": rows[p]["engine_id"], "name": rows[p]["label"],
                     "kind": rows[p]["kind"], "score": None, "why": [{"chosen": "category detail"}]}
                    for p in picks if p in rows])
        other = " ".join(d.get("other") or "" for d in (goal.get("category_details") or {}).values()).strip()
        extend(G.category_options(ctx.conn, goal.get("category") or "job",
                                  " ".join(filter(None, [other, goal.get("original_text"), interest_text(ctx.state)])),
                                  limit=n))
    if path == "dont_know":
        prof = goal.get("professions") or {}
        if prof.get("picks"):
            extend(G.goals_from_careers(ctx.conn, prof["picks"], n))
        if prof.get("other"):
            extend(G.rank_goals(ctx.conn, prof["other"], top_n=n))
    t = interest_text(ctx.state)
    if len(out) < n and t:
        extend(G.rank_goals(ctx.conn, t, top_n=n))
    if not out:
        extend(G.category_options(ctx.conn, "job", "", limit=n))
    ctx.cache["suggestions"] = out
    return out


def p_goal_suggestions(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    scores = interest_goal_scores(ctx)
    cl = claims(ctx)
    opts = []
    for g in suggestion_list(ctx):
        pc = G.pros_cons(ctx.conn, ctx.kb, g["goal_id"], ctx.state, cl, scores, ctx.cfg)
        opts.append(_goal_opt(g, pc))
    opts.append(Option(value="explore", label="None yet: I want to keep exploring",
                       detail={"note": "An exploration profile: a little time samples each goal; no goal-specific "
                                       "readiness is claimed."}))
    return opts


# programme id suffix -> the department whose courses the programme mostly requires (BTECH_CSE -> CS)
_OWN_DEPT = {"CSE": "CS", "BSBE": "BSE"}


def p_excluded_subjects(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    """The subjects the recommender can leave out (config recommender.student_policy.exclusions.subjects), shaped by
    the student's programme: subject areas that appear in its template come first, then the areas with the most
    courses on offer; the programme's own department is not offered (its courses are mostly required anyway).
    Mathematics, the subject most often asked about, is always offered."""
    from recommendation_system.src.models import template_semester_for
    from recommendation_system.src.student_policy import settings
    subjects = (settings().get("exclusions") or {}).get("subjects") or {}
    limit = int(ctx.cfg["suggestions"].get("excluded_subjects", 8))
    pid = (ctx.state.get("profile") or {}).get("programme_id") or ""
    suffix = pid.split("_", 1)[1] if "_" in pid else ""
    own = _OWN_DEPT.get(suffix, suffix)

    def dept_of(code: str) -> str:
        m = re.match(r"[A-Z]+", code)
        return m.group() if m else ""

    in_template: dict[str, int] = {}
    offered: dict[str, int] = {}
    for c in ctx.kb.structure.courses:
        d = dept_of(c.code)
        offered[d] = offered.get(d, 0) + 1
        if pid and (template_semester_for(c, pid) or pid in ((c.model_extra or {}).get("slot_for") or {})):
            in_template[d] = in_template.get(d, 0) + 1
    ranked = []
    for name, spec in subjects.items():
        depts = [str(d).upper() for d in spec.get("depts") or []]
        if own and own in depts and name != "mathematics":
            continue
        ranked.append((name != "mathematics", -sum(in_template.get(d, 0) for d in depts),
                       -sum(offered.get(d, 0) for d in depts), name, depts))
    ranked.sort()
    return [Option(value=name, label=name[0].upper() + name[1:],
                   detail={"departments": depts, "note": "courses your programme requires stay"})
            for *_, name, depts in ranked[:limit]]


def p_goal_secondary(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    """Goals beside the main one: first the ones the student's interests and activities point at (with the goals'
    own topics counted, so "game design" and "video editing" reach their workbook goals), then the main goal's
    neighbours. Before, only the main goal's suggestions were offered, so an SDE student with game-design interests
    was never shown a game-design goal (S1 simulation)."""
    acc = ((ctx.state.get("goal") or {}).get("accepted") or {}).get("concept_ref")
    n = ctx.cfg["suggestions"]["goals"]
    out: list[dict[str, Any]] = []
    t = interest_text(ctx.state)
    for g in (G.rank_goals(ctx.conn, t, top_n=n + 3, via_topics=True) if t else []) + suggestion_list(ctx):
        if g["concept_ref"] != acc and all(x["concept_ref"] != g["concept_ref"] for x in out) and fits_programme(ctx, g):
            out.append(g)
    return [_goal_opt(g) for g in out[:n + 3]]


def p_priority_skills(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    acc = (ctx.state.get("goal") or {}).get("accepted") or {}
    model = A.requirement_model(ctx.kb, acc.get("goal_id", ""), ctx.cfg)
    outs = {o["skill_id"]: o for o in A.assess_outcomes(model, claims(ctx))}
    lim = ctx.cfg["requirements"]["priority_skill_limit"]
    opts = []
    for o in model["outcomes"][:lim]:
        a = outs.get(o["skill_id"], {})
        lab = a.get("evidence_label", "unknown")
        opts.append(Option(value=o["skill_id"], label=o["name"], preselected=lab in ("self_declared", "backed"),
                           detail={"goal_weight": round(o["weight"], 4), "essential": o["essential"],
                                   "target_level": o["target_level"], "evidence_label": lab,
                                   "reason": ("essential for" if o["essential"] else "useful for") +
                                   f" {model.get('goal_name', '')}"}))
    return opts


def diag_plan(ctx: Ctx) -> dict[str, Any]:
    if "diag_plan" in ctx.cache:
        return ctx.cache["diag_plan"]
    acc = (ctx.state.get("goal") or {}).get("accepted") or {}
    model = A.requirement_model(ctx.kb, acc.get("goal_id", ""), ctx.cfg)
    sel = A.select_diagnostic(A.assess_outcomes(model, claims(ctx)), ctx.cfg)
    items = []
    if sel["selected_skill_ids"]:
        items = ctx.conn.execute(
            "SELECT item_id, skill_primary, bloom_level, format, doc FROM assessment.item WHERE status = 'validated' "
            "AND invalid_at IS NULL AND student_id IS NULL AND skill_primary = ANY(%s) "
            "AND format = ANY(%s) ORDER BY skill_primary, bloom_level, item_id",
            # the bank stores four-option MCQs as "mcq_4"; matching only "mcq" left every validated item out
            (sel["selected_skill_ids"], ["mcq", "MCQ", "mcq_4", "MCQ_4", "numeric", "NUMERIC"])).fetchall()
    sel["bank_items"] = len(items)
    ctx.cache["diag_plan"] = sel
    ctx.cache["diag_items"] = items
    return sel


def p_diagnostic_offer(ctx: Ctx, q: dict[str, Any]) -> list[Option]:
    plan = diag_plan(ctx)
    known = A.engine_skills(ctx.kb)
    names = [known[s].name if s in known else s for s in plan["selected_skill_ids"]]
    detail = {"skills": names, "reasons": plan["selection_reasons"], "bank_items": plan["bank_items"],
              "question_limit": plan["question_limit"]}
    if not plan["bank_items"]:
        # say what will actually happen: nothing schedules a check later (ONB-03)
        detail["note"] = ("No validated questions for these skills are in the question bank yet, so the check "
                          "can't run now. These skills will stay marked as not yet assessed.")
    return [Option(value="yes", label="Yes, start the check", detail=detail),
            Option(value="later", label="Later"), Option(value="no", label="No, skip it")]


PROVIDERS: dict[str, Callable[[Ctx, dict[str, Any]], list[Option]]] = {
    "programmes": p_programmes, "programme_confirm": p_programme_confirm, "terms": p_terms, "goal_confirm": p_goal_confirm,
    "goal_candidates": p_goal_candidates, "category_roles": p_category_roles, "skill_themes": p_skill_themes,
    "professions": p_professions, "goal_suggestions": p_goal_suggestions, "goal_secondary": p_goal_secondary,
    "excluded_subjects": p_excluded_subjects,
    "priority_skills": p_priority_skills, "diagnostic_offer": p_diagnostic_offer,
}

_SPEC_FIELDS = ("allow_other", "allow_none", "allow_not_sure", "allow_skip", "max_select", "ranked", "min", "max",
                "upload_kind")


BASKET_LABEL = {"HSS": "humanities and social sciences (HSS) elective", "DE": "department elective",
                "OE": "open elective", "DC_ALT": "alternative core course (DC-ALT)", "SCHEME": "scheme course"}


def basket_question(ctx: Ctx, qid: str) -> Question:
    _, typ, sem, _i = qid.split(":")
    opts = []
    pid = (ctx.state.get("profile") or {}).get("programme_id") or ctx.state.get("programme_id")
    # the programme's own default pool first: an institute-wide KB (D48) has hundreds of open electives
    pooled = lambda c: bool(pid) and pid in ((c.model_extra or {}).get("slot_for") or {})  # noqa: E731
    for c in sorted(ctx.kb.structure.courses, key=lambda c: (not pooled(c), c.code)):
        if effective_course_type(c, pid) == typ and earliest_semester_for(c, pid) <= int(sem):
            opts.append(Option(value=c.code, label=f"{c.code} {c.title}"))
    return Question(id=qid, step="academic", kind="single",
                    prompt=f"Which {BASKET_LABEL.get(typ, typ + ' course')} did you take in semester {sem}?",
                    options=opts[:12], allow_other=True, allow_not_sure=True, allow_skip=True,
                    context={"basket": {"type": typ, "semester": int(sem)}})



def render(ctx: Ctx, q: dict[str, Any]) -> Question:
    if q.get("dynamic") == "basket":
        return basket_question(ctx, q["id"])
    if q.get("dynamic") == "confidence":
        sid = q["id"].split(":", 1)[1]
        known = A.engine_skills(ctx.kb)
        name = known[sid].name if sid in known else sid
        return Question(id=q["id"], step="skills", kind="scale",
                        prompt=f"How confident are you in {name}? This is your own view, not a score.",
                        options=[Option(**o) for o in C.flow()["scale_anchors"]], allow_skip=True)
    if q.get("dynamic") == "diag":
        item_id = q["id"].split(":", 1)[1]
        row = ctx.conn.execute("SELECT format, doc FROM assessment.item WHERE item_id = %s", (item_id,)).fetchone()
        doc = row["doc"] if row else {}
        opts = [Option(value=str(o.get("option_id")), label=str(o.get("text", ""))) for o in doc.get("options") or []]
        d = ctx.state.get("diagnostic") or {}
        n = len(d.get("attempts") or []) + len(d.get("skipped_items") or []) + 1   # skipped ones were shown too
        return Question(id=q["id"], step="baseline", kind="single" if opts else "number",
                        prompt=f"Question {n} of at most {ctx.cfg['diagnostic']['question_limit']}: "
                               f"{doc.get('stem', '')}", options=opts, allow_skip=True,
                        context={"i_dont_know": "choose Skip"})
    opts = [Option(**o) for o in q.get("options", []) or []]
    if q.get("options_from"):
        opts = PROVIDERS[q["options_from"]](ctx, q)
    kw = {k: q[k] for k in _SPEC_FIELDS if k in q}
    question = Question(id=q["id"], step=q["step"], kind=q["kind"], prompt=q["prompt"], options=opts, **kw)
    if question.max_select:  # never pre-select more than may be sent back
        on = [o for o in question.options if o.preselected][question.max_select:]
        for o in on:
            o.preselected = False
    if q["id"] == "dk_skills" and any(o.preselected and (o.detail or {}).get("source") == "resume"
                                      for o in question.options):
        # said only when a resume really pre-selected something (with no resume the note was simply untrue)
        question.prompt += " I've pre-selected what your resume shows."
    if q["id"] == "gradesheet_confirm":
        ext = dict((ctx.state.get("extraction") or {}).get("gradesheet") or {})
        led = ctx.state.get("ledger") or {}
        if led.get("corrections"):  # show the rows as corrected, which is what "Looks right" confirms
            ext.update({"courses": led.get("courses", []), "cpi": led.get("cpi"),
                        "pending_references": led.get("pending_references", []),
                        "corrections_applied": led["corrections"]})
        question.context = {"extraction": ext}
    elif q["id"] == "resume_confirm":
        question.context = {"extraction": (ctx.state.get("extraction") or {}).get("resume")}
    elif q["id"] == "programme_confirm":
        sug = (ctx.state.get("profile") or {}).get("programme_suggestion") or {}
        typed = (ctx.state.get("profile") or {}).get("programme_custom")
        question.prompt = f"I don't have '{typed}'. The closest programme I have is {sug.get('name')}. Is that yours?"
    elif q["id"] == "skills_known":
        g = ctx.state.get("goal") or {}
        name = (g.get("accepted") or {}).get("name")
        if name:
            question.prompt = f"These skills matter most for your main goal, {name}. Which have you studied or used?"
        if g.get("secondary"):
            question.context = {"note": f"Only your main goal is assessed here. Your second goal "
                                        f"({g['secondary'].get('name')}) is saved for planning."}
    elif q["id"] == "goal_confirm":
        cands = (ctx.state.get("goal") or {}).get("candidates") or []
        if cands:
            question.prompt = f"Did you mean: {cands[0]['name']}?"
    elif q["id"] == "review":
        # a preview from the same function the commit stores, built without writing anything (ONB-04)
        from .flow import report as build_report
        question.context = {"report": {**build_report(ctx), "status": "preview"}}
    return question


def parse_number(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(m.group(0)) if m else None
