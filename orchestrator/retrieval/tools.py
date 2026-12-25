"""Retrieval tools (build plan R2, R5, RC): parameterised reads of the views, returning fact cards.

Every tool has the same shape: ``tool(rt, ent, args) -> ToolOut``. ``rt`` carries the read-only session, the
student's context and the clock; ``ent`` is the resolved entity (None for tools that need none). Card text is
rendered here from columns by a fixed sentence per card kind, never taken from the model, and every number, code
and date in it is also a card field, so the composer can bind it as a slot.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

from . import config
from .db import KBReader
from recommendation_system.src.models import Course, effective_course_type

from .models import Candidate, FactCard, Personal, StudentContext

PARITY = {"ODD": "odd", "EVEN": "even"}


@dataclass
class Runtime:
    reader: KBReader
    ctx: StudentContext
    now: datetime
    kb: Any = None                        # the engine KB adapter; its ug_rules come from kb.rule (D35)
    embedder: Optional[Callable[[list[str]], list[list[float]]]] = None
    model: Optional[str] = None
    resolve: Optional[Callable[..., Any]] = None  # resolve_entity bound to this runtime (career bridge)


@dataclass
class ToolOut:
    cards: list[FactCard] = field(default_factory=list)
    lead: Optional[str] = None
    empty_reason: Optional[str] = None
    empty_text: Optional[str] = None
    truncated: Optional[dict[str, int]] = None
    flags: list[str] = field(default_factory=list)
    tried: list[str] = field(default_factory=list)  # ladder rungs run, in order (D91); the audit records them
    trace: Optional[dict[str, Any]] = None  # fused search's per-leg trace (D110), for /api/retrieval/debug


def ladder(rungs: list[tuple[str, Callable[[], list[Any]]]]) -> tuple[list[Any], list[str]]:
    """The lookup ladder (D91): run the rungs in order (exact link, then wider matches on the same table) and stop at
    the first that finds rows. A tool returns empty only after every rung failed, and ``tried`` says which ran, so
    the audit tells "not in the data" from "the link is missing". Before, each tool had one hand-picked path: an
    entity with no id link to a table (sk_mass_transfer -> 0 resources while 29 titles matched) came back empty."""
    tried: list[str] = []
    for name, fn in rungs:
        tried.append(name)
        rows = fn()
        if rows:
            return rows, tried
    return [], tried


def linked(rt: Runtime, ref: str, dst_type: str, limit: Optional[int] = None) -> list[dict[str, Any]]:
    """The concept crosswalk (D92, layer 1): entities of ``dst_type`` about the same thing as ``ref``, strongest
    first (explicit id link, then name, then meaning). One read for every tool, instead of each tool knowing which
    keys join which tables. Rows: dst_ref, method, score. Built by backend/app/ingest/concept_links.py."""
    rows, _ = rt.reader.rows(
        "SELECT dst_ref, method, score FROM kb.concept_link WHERE src_ref = %s AND dst_type = %s "
        "ORDER BY CASE method WHEN 'explicit' THEN 0 WHEN 'name' THEN 1 ELSE 2 END, score DESC, dst_ref",
        (ref, dst_type), cap=limit or config.get("concept_link.read_cap"))
    return rows


def linked_ids(rt: Runtime, ref: str, dst_type: str, limit: Optional[int] = None) -> list[str]:
    return [r["dst_ref"].split(":", 1)[1] for r in linked(rt, ref, dst_type, limit)]


_TITLE_STOP = set("a an and of the to in on for with by from at or is are video videos lecture lectures notes "
                  "resource resources material materials course nptel".split())


def title_words(text: str) -> list[str]:
    """Content words of a label or question for a title match ("NPTEL videos on mass transfer" -> mass, transfer)."""
    return [w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower()) if w not in _TITLE_STOP][:5]


# ---------------------------------------------------------------- formatting helpers
def short_words(text: str, n: int) -> str:
    """At most ``n`` characters, cut at a word boundary, with an ellipsis when cut."""
    t = " ".join(str(text or "").split()).rstrip(" .")
    if len(t) <= n:
        return t
    cut = t[:n].rsplit(" ", 1)[0].rstrip(" ,;:")
    return cut + "..."


def title_case(t: Optional[str]) -> str:
    t = (t or "").strip()
    if t and t.upper() == t and any(ch.isalpha() for ch in t):  # catalogue titles are often all capitals
        small = {"and", "of", "in", "for", "to", "the", "a", "an", "with", "on"}
        orig = t.split()
        out = []
        for i, w in enumerate(orig):
            core = w.strip("()[],.:;-")
            if w.startswith("(") and 2 <= len(core) <= 5:  # "(GIS)": an acronym in brackets stays as it is
                out.append(w)
            elif i and w.lower() in small:
                out.append(w.lower())
            else:
                out.append(w[:1].upper() + w[1:].lower())
        t = " ".join(out)
    return t


def num(x: Any) -> str:
    if x is None:
        return ""
    f = float(x)
    return f"{f:g}"


def term_label(term: Optional[str]) -> str:
    if not term:
        return ""
    m = re.match(r"^(\d{4})-(ODD|EVEN)$", term)
    return f"the {PARITY[m.group(2)]} semester {term}" if m else term


def offered_words(offered: Any) -> Optional[str]:
    offered = [o for o in (offered or []) if o in PARITY]
    if not offered:
        return None
    return "both semesters" if len(set(offered)) > 1 else f"the {PARITY[offered[0]]} semester"


def join_or(xs: list[str], word: str = "or") -> str:
    xs = [x for x in xs if x]
    return xs[0] if len(xs) == 1 else (", ".join(xs[:-1]) + f" {word} " + xs[-1]) if xs else ""


def source_of(row: dict[str, Any], label: str) -> dict[str, Any]:
    return {"label": label, "source_type": row.get("source_type"), "source_url": row.get("source_url"),
            "as_of": row.get("as_of_semester"), "ingest_run_id": row.get("ingest_run_id")}


def _members(ent: Candidate) -> list[str]:
    ids = [m["id"] for m in ent.detail.get("members", [])]
    own = ent.entity_ref.split(":", 1)[1]
    return ids or [own]


# ---------------------------------------------------------------- prerequisites
def prereq_groups(row: dict[str, Any]) -> tuple[list[tuple[str, list[str]]], Optional[str]]:
    """[(AND|OR, codes)], raw text. The engine tree first (what the solver enforces), else catalogue edges."""
    expr = row.get("prereq_expr")
    if expr:
        out: list[tuple[str, list[str]]] = []

        def walk(e: Any) -> None:
            if isinstance(e, str):
                out.append(("AND", [e]))
            elif isinstance(e, dict):
                for op in ("AND", "OR"):
                    if op in e:
                        flat = [x for x in e[op] if isinstance(x, str)]
                        if flat:
                            out.append((op, flat))
                        for x in e[op]:
                            if isinstance(x, dict):
                                walk(x)
        walk(expr)
        return out, None
    groups: dict[str, tuple[str, list[str]]] = {}
    for edge in row.get("prereq_edges") or []:
        op = "OR" if str(edge.get("expression") or "").upper().startswith("OR") else "AND"
        g = groups.setdefault(str(edge.get("group") or edge["code"]), (op, []))
        g[1].append(edge["code"])
    if groups:
        return list(groups.values()), None
    raw = row.get("prereq_text")
    return [], (None if row.get("prereq_none_stated") or not raw else str(raw)[:160])


def eligibility(groups: list[tuple[str, list[str]]], have: set[str]) -> tuple[bool, list[str]]:
    missing: list[str] = []
    for op, codes in groups:
        if op == "OR":
            if not any(c in have for c in codes):
                missing.append(join_or(codes))
        else:
            missing += [c for c in codes if c not in have]
    return not missing, missing


def needs_text(groups: list[tuple[str, list[str]]]) -> str:
    parts = [("one of " + join_or(c)) if op == "OR" and len(c) > 1 else join_or(c, "and") for op, c in groups]
    return join_or(parts, "and")


# ---------------------------------------------------------------- courses
def _course_row(rt: Runtime, code: str) -> Optional[dict[str, Any]]:
    rows, _ = rt.reader.rows("SELECT * FROM kb.v_course_card WHERE code = %s", (code,))
    return rows[0] if rows else None


def _course_personal(rt: Runtime, row: dict[str, Any]) -> tuple[Personal, list[str]]:
    c, code = rt.ctx, row["code"]
    groups, _ = prereq_groups(row)
    ok, missing = eligibility(groups, set(c.completed) | set(c.current))
    p = Personal(completed=code in c.completed, current=code in c.current,
                 in_plan_term=c.pins.get(code) or c.plan_terms.get(code),
                 eligible=ok if groups else None, missing_prereqs=missing)
    lines = []
    if p.completed:
        lines.append("You've completed it.")
    elif p.current:
        lines.append("You're taking it this semester.")
    elif p.in_plan_term:
        lines.append(f"Your plan has it in {term_label(p.in_plan_term)}.")
    # stated, so the reply never asks the student what their record already says (sim 3 Q11: "Have you completed
    # ESC111M, ESC112M and ESC113M?")
    if groups and not p.completed and not p.current:
        lines.append("You've cleared its prerequisites." if ok else
                     f"Your record doesn't show {join_or(missing, 'and')} yet.")
    return p, lines


def _slot_for_student(rt: Runtime, row: dict[str, Any]) -> Optional[str]:
    """The slot the course fills for this student's programme (D48): CS330 is DC for B.Tech CSE and an open
    elective for B.Tech ChE. Rows without the engine fields (a database before migration 0019) keep the stored type."""
    if row.get("course_type") is None or "engine_extra" not in row:
        return row.get("course_type")
    extra = {k: v for k, v in (row.get("engine_extra") or {}).items() if k in ("template_semesters", "slot_for")}
    c = Course(code=row["code"], title=row.get("engine_title") or row.get("title") or row["code"],
               dept=row.get("engine_dept") or "", credits=int(row.get("engine_credits") or 0),
               type=row["course_type"], **extra)
    return effective_course_type(c, rt.ctx.programme_id)


def course_card(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """One course's catalogue card: code, title, credits, L-T-P, usual semester, prerequisites, and the student's
    own status with it (done, taking, in plan, slot it would fill).

    Plans: DESCRIBE (course), WHERE_TAUGHT (course), COMPARE (course, up to two).
    Reads: kb.v_course_card through ``_course_row``; offered_in is one year's data, so the card is flagged inferred.
    Empty: NOT_IN_KB when the code is not in the catalogue.
    Known gaps (tool review 2026-12-02): the card has no syllabus content, so "what does CHE221 cover?" (Q1) gets
    credits and prerequisites only; DESCRIBE on a course should also run ``skills_taught``. COMPARE "for my goal"
    (Q18) gets two cards with no link to the goal: ``goal_requirements`` is not in that plan.
    """
    assert ent is not None
    code = ent.entity_ref.split(":", 1)[1]
    row = _course_row(rt, code)
    if row is None:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have {code} in my data.")
    title = title_case(row["title"])
    groups, raw = prereq_groups(row)
    when = offered_words(row.get("offered_in"))
    fields = {"code": code, "title": title, "credits": num(row["credits"]), "ltp": row.get("ltp"),
              "offered": when, "needs": needs_text(groups) or raw, "course_type": _slot_for_student(rt, row)}
    s = f"{code} {title}: {fields['credits']} credits" if row["credits"] is not None else f"{code} {title}"
    if when:
        s += f", usually offered in {when}"
    if groups:
        s += f"; needs {needs_text(groups)} first"
    elif raw:
        s += f"; prerequisites as listed: {raw}"
    s += "."
    par = args.get("parity")
    offered = {str(x).upper() for x in (row.get("offered_in") or [])}
    if par and offered and par not in offered and "BOTH" not in offered:
        # "next semester": the plan service sets the parity from the student's term (sim 3 Q11: CS201 is odd-only)
        s += f" It isn't usually offered in the {par.lower()} semester."
    p, plines = _course_personal(rt, row)
    flags = [] if row["in_engine_kb"] else ["not_in_planning_kb"]
    if not row["in_engine_kb"] and not plines:
        plines.append("It isn't in your programme's planning data yet, so I can't plan it for you.")
    return ToolOut(cards=[FactCard(fact_id=f"kb:course:{code}", entity_ref=ent.entity_ref, entity_type="course",
                                   fields=fields, personal=p, text=" ".join([s, *plines]),
                                   source=source_of(row, "course catalogue" if row["in_catalogue"] else "course KB"),
                                   flags=flags + (["inferred"] if when else []))])


HALF_WORDS = {"first": " (first half only)", "second": " (second half only)", "full": ""}


def _term_offerings(rt: Runtime, code: str) -> list[dict[str, Any]]:
    """The per-term schedule rows for a course (kb.offering, D35): which term, which half, credits. No times."""
    rows, _ = rt.reader.rows(
        "SELECT term, term_alias, parity, half, slot, credits, course_types, source_type FROM kb.offering "
        "WHERE (code = %s OR catalogue_code = %s) AND invalid_at IS NULL ORDER BY term_alias, section", (code, code),
        cap=20)
    seen, out = set(), []
    for r in rows:  # sections (A, B, ...) of one term are one offering for this answer
        if r["term"] not in seen:
            seen.add(r["term"])
            out.append(r)
    return out


def offerings(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """When a course runs: the published per-term schedules (kb.offering) first; for a course the schedules do not
    list, the engine KB's offered_in, labelled 'usually'. ``args['parity']`` (ODD / EVEN) answers "is it offered in
    the even sem?" with yes or no, and a wrong premise is flagged ``premise_mismatch`` so the reply corrects it.

    Plans: WHEN (course).
    Reads: kb.offering, kb.v_course_card.
    Empty: NOT_IN_KB for an unknown code; NOT_INGESTED_YET when neither source has the course.
    """
    assert ent is not None
    code = ent.entity_ref.split(":", 1)[1]
    row = _course_row(rt, code)
    if row is None:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have {code} in my data.")
    terms = _term_offerings(rt, code)
    if terms:
        return _scheduled(rt, ent, row, code, terms, args.get("parity"))
    offered = [o for o in (row.get("offered_in") or []) if o in PARITY]
    title = title_case(row["title"])
    if not offered:
        return ToolOut(empty_reason="NOT_INGESTED_YET",
                       empty_text=f"I don't have offering data for {code} {title} yet.")
    asked = args.get("parity")
    when = offered_words(offered)
    fields = {"code": code, "title": title, "offered": when, "asked": PARITY.get(asked or "", None)}
    if asked:
        yes = asked in offered
        fields["answer"] = "yes" if yes else "no"
        s = (f"Yes, {code} {title} is usually offered in the {PARITY[asked]} semester" if yes and len(offered) == 1
             else f"Yes, {code} {title} usually runs in both semesters" if yes
             else f"No, {code} {title} usually runs only in the {PARITY[offered[0]]} semester")
    else:
        s = f"{code} {title} is usually offered in {when}"
    s += " (from one year's offerings)."
    p, plines = _course_personal(rt, row)
    flags = ["inferred"] + ([] if not asked or asked in offered else ["premise_mismatch"])
    return ToolOut(cards=[FactCard(fact_id=f"kb:offering:{code}", entity_ref=ent.entity_ref, entity_type="course",
                                   fields=fields, personal=p, text=" ".join([s, *plines]),
                                   source=source_of(row, "offerings (inferred)"), flags=flags)])


def _scheduled(rt: Runtime, ent: Candidate, row: dict[str, Any], code: str, terms: list[dict[str, Any]],
               asked: Optional[str]) -> ToolOut:
    title = title_case(row["title"])
    parities = sorted({t["parity"] for t in terms if t["parity"] in PARITY})
    listed = join_or([f"{t['term']} ({PARITY.get(t['parity'], t['parity'].lower())} semester)"
                      f"{HALF_WORDS.get(t['half'], '')}" for t in terms], "and")
    fields = {"code": code, "title": title, "offered": listed, "asked": PARITY.get(asked or "", None),
              "terms": ", ".join(t["term"] for t in terms)}
    if asked:
        yes = asked in parities
        fields["answer"] = "yes" if yes else "no"
        s = (f"Yes, {code} {title} is on the {PARITY[asked]} semester schedule: {listed}" if yes
             else f"No, {code} {title} is scheduled only in {listed}")
    else:
        s = f"{code} {title} is scheduled in {listed}"
    s += "."
    p, plines = _course_personal(rt, row)
    flags = [] if not asked or asked in parities else ["premise_mismatch"]
    return ToolOut(cards=[FactCard(fact_id=f"kb:offering:{code}", entity_ref=ent.entity_ref, entity_type="course",
                                   fields=fields, personal=p, text=" ".join([s, *plines]),
                                   source={"label": "course schedules", "source_type": terms[0]["source_type"]},
                                   flags=flags)])


def prereq_check(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Can the student take this course: its prerequisite groups (AND / OR) checked against the courses the student
    has completed or is taking now.

    Plans: ELIGIBILITY (course).
    Reads: the engine prerequisite tree first (what the solver enforces), else the catalogue edges; the student's
    completed and current courses from the context.
    Empty: NOT_IN_KB for an unknown code. When the catalogue has only free text ("CHE221 or consent"), the text is
    quoted and the card is flagged ``unchecked``: the record was NOT compared (Q2's UNCHECKED). It never checks
    rules (summer terms, backlogs, credit limits); those questions belong to RULE / ``rule_lookup`` (Q6 was routed
    here by "Can I …" and resolved "summer course" as a course).
    """
    assert ent is not None
    code = ent.entity_ref.split(":", 1)[1]
    row = _course_row(rt, code)
    if row is None:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have {code} in my data.")
    groups, raw = prereq_groups(row)
    have = set(rt.ctx.completed) | set(rt.ctx.current)
    ok, missing = eligibility(groups, have)
    title = title_case(row["title"])
    fields = {"code": code, "title": title, "needs": needs_text(groups) or raw, "missing": join_or(missing, "and")}
    if not groups and not raw:
        s = f"{code} {title} has no listed prerequisites."
    elif not groups:
        s = f"{code} {title} lists its prerequisites as: {raw}. I can't check that against your record."
    elif ok:
        done = [c for _, cs in groups for c in cs if c in have]
        s = f"{code} {title} needs {needs_text(groups)} first. You have {join_or(done, 'and')}, so you can take it."
    else:
        s = f"{code} {title} needs {needs_text(groups)} first. You still need {join_or(missing, 'and')}."
    p, _ = _course_personal(rt, row)
    return ToolOut(cards=[FactCard(fact_id=f"kb:prereq:{code}", entity_ref=ent.entity_ref, entity_type="course",
                                   fields=fields, personal=p, text=s, source=source_of(row, "course prerequisites"),
                                   flags=[] if groups else ["unchecked"])])


def skills_taught(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """What a course builds: up to five skills from the course skill map, strongest first, each with the syllabus line
    that supports it and the student's mastery when known.

    Plans: TEACHES (course), COMPARE (course).
    Reads: kb.v_course_skill (one row per skill per source list; the same skill name counts once). Skills are ranked
    by support (engine map, then syllabus evidence that names the skill, then the course's top workbook weight);
    unsupported rows are left out when two or more supported ones exist.
    Empty: NOT_IN_KB when the course has no skill map yet.
    """
    assert ent is not None
    code = ent.entity_ref.split(":", 1)[1]
    rows, _ = rt.reader.rows(
        "SELECT skill_id, skill_name, max(weight) AS weight, string_agg(DISTINCT basis, ',') AS basis, "
        "max(evidence) AS evidence, max(source_type) AS source_type, max(source_url) AS source_url, "
        "max(ingest_run_id) AS ingest_run_id, max(as_of_semester) AS as_of_semester FROM kb.v_course_skill "
        "WHERE course_code = %s GROUP BY skill_id, skill_name ORDER BY max(weight) DESC NULLS LAST, skill_name",
        (code,), cap=50)
    if not rows:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have a skill map for {code} yet.")
    by_name: dict[str, dict[str, Any]] = {}
    top_w = max((r["weight"] or 0) for r in rows)
    for r in rows:  # the same skill name from two lists counts once; it keeps every list's support
        k = r["skill_name"].lower()
        g = by_name.setdefault(k, {**r, "support": 0, "evidence": None})
        words = set(title_words(r["skill_name"]))
        ev = (r.get("evidence") or "")
        basis = set((r.get("basis") or "").split(","))
        # support (review 2 Q9: CHE221 listed "Measure theory", a workbook-only row at the lowest weight, and
        # "Calculus and real analysis", whose syllabus evidence is about the laws of thermodynamics):
        #   engine map 3; syllabus evidence that names the skill 2; the course's top workbook weight 1; else 0
        sup = 3 if "engine" in basis else 2 if ev and any(w in ev.lower() for w in words) else \
            1 if r["weight"] and r["weight"] >= top_w - 1e-6 else 0
        if sup >= g["support"]:
            g["support"] = sup
            if sup == 2:
                g["evidence"] = ev
    ranked = sorted(by_name.values(), key=lambda g: (-g["support"], -(g["weight"] or 0), g["skill_name"]))
    backed = [g for g in ranked if g["support"] > 0]
    picked = backed if len(backed) >= 2 else ranked  # unsupported rows only when little else is known
    n = len(picked)
    cards = []
    for r in picked[:5]:
        m = rt.ctx.mastery.get(r["skill_id"])
        ev = f' (syllabus: "{r["evidence"][:90].strip()}...")' if r.get("evidence") else ""
        cards.append(FactCard(fact_id=f"kb:skill_of:{code}:{r['skill_id']}", entity_ref=f"skill:{r['skill_id']}",
                              entity_type="skill", fields={"skill": r["skill_name"], "course": code},
                              personal=Personal(mastery=m) if m is not None else None,
                              text=f"{code} builds {r['skill_name']}{ev}.", source=source_of(r, "course skill map")))
    return ToolOut(cards=cards, lead=f"{code} builds {n} skill{'s' if n != 1 else ''} in my data:",
                   truncated={"shown": len(cards), "total": n} if n > len(cards) else None)


INTRO_WORDS = {"introduction", "introductory", "fundamental", "foundation", "basic", "element", "elementary",
               "principle"}


def _plain_words(text: str) -> list[str]:
    """A title or skill name as comparable words, with plain character checks: letters and digits kept, anything
    else a space, "and" dropped, a plural "s" dropped. "Machine Lear ning" and "machine learning" compare equal once
    joined; so do "DATA STRUCTURE & ALGORITHM" and "Data structures and algorithms"."""
    spaced = "".join(ch if ch.isalnum() else " " for ch in (text or "").lower())
    out = []
    for w in spaced.split():
        if w == "and":
            continue
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def _names_skill(skill_words: list[str], title_words: list[str]) -> bool:
    """The title says the skill: its words, run together, sit in the title's run-together words and start and end on
    word edges. Run together because the catalogue splits words ("Lear ning"); on word edges so "sign" is not found
    inside "design"."""
    key, joined = "".join(skill_words), "".join(title_words)
    edges, at = {0}, 0
    for w in title_words:
        at += len(w)
        edges.add(at)
    i = joined.find(key)
    while i != -1:
        if i in edges and i + len(key) in edges:
            return True
        i = joined.find(key, i + 1)
    return False


def _is_intro(words: list[str]) -> bool:
    """The title starts with an introductory word ("Introduction to ...", "Fundamentals of ...")."""
    rest = words[1:] if words[:1] in (["a"], ["an"]) else words
    return bool(rest) and rest[0] in INTRO_WORDS


def courses_for_skill(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Which courses teach a skill, ranked for this student: courses in their plan or taken now first, then plannable
    ones, then their own department, then by weight. Each line says the student's status with that course.

    Plans: DESCRIBE (skill), WHO_TEACHES (skill), PATH (skill); also called by ``where_taught`` for a skill.
    Reads: kb.v_course_skill joined with kb.v_course_card; if this list's copy of the skill has no course links, the
    skills whose names are near it (word_similarity >= 0.8); then the courses kb.concept_link ties to the skill
    (through a topic that teaches it, by name or by meaning; D92).
    Empty: NOT_IN_KB.
    Known gaps (tool review 2026-12-02): it takes one resolved skill. An ambiguous mention ("how fast reactions
    happen", Q7) never reaches it: the resolver asks instead of running it over the close candidates. It is not in
    the REQUIRES plan; a track question gets courses from ``courses_for_track`` instead (D92).
    """
    assert ent is not None
    ids = _members(ent)
    sql = (
        "SELECT s.course_code, max(s.weight) AS weight, bool_or(s.basis = 'rubric') AS curated, c.title, c.credits, "
        "c.offered_in, c.prereq_expr, "
        "c.prereq_edges, c.prereq_text, c.prereq_none_stated, c.in_engine_kb, c.dept, c.source_type, c.source_url, "
        "c.ingest_run_id, c.as_of_semester, c.code "
        "FROM kb.v_course_skill s JOIN kb.v_course_card c ON c.code = s.course_code "
        "WHERE s.skill_id = ANY(%s) GROUP BY s.course_code, c.title, c.credits, c.offered_in, c.prereq_expr, "
        "c.prereq_edges, c.prereq_text, c.prereq_none_stated, c.in_engine_kb, c.dept, c.source_type, c.source_url, "
        "c.ingest_run_id, c.as_of_semester, c.code")
    rows, _ = rt.reader.rows(sql, (ids,), cap=300)
    if not rows:  # this list's copy of the skill has no course links: try closely named skills in the other lists
        near, _ = rt.reader.rows("SELECT skill_id FROM kb.v_skill WHERE word_similarity(lower(%s), lower(name)) >= 0.8 "
                                 "AND skill_id <> ALL(%s) LIMIT 20", (ent.label, ids), cap=20)
        if near:
            rows, _ = rt.reader.rows(sql, ([r["skill_id"] for r in near],), cap=300)
    tried = ["skill_map", "near_names"]
    if not rows:  # no course skill map row: the courses the crosswalk links to this skill (via topics, names) (D92)
        tried.append("crosswalk")
        hits = linked(rt, ent.entity_ref, "course")
        if hits:
            score = {h["dst_ref"].split(":", 1)[1]: h["score"] for h in hits}
            rows, _ = rt.reader.rows(
                "SELECT code AS course_code, NULL::real AS weight, title, credits, offered_in, prereq_expr, "
                "prereq_edges, prereq_text, prereq_none_stated, in_engine_kb, dept, source_type, source_url, "
                "ingest_run_id, as_of_semester, code FROM kb.v_course_card WHERE code = ANY(%s)", (list(score),),
                cap=50)
            for r in rows:
                r["weight"] = score.get(r["code"])
    from_text = False
    if not rows and len((ent.label or "").strip()) >= 2:
        # last resort: courses that list the skill as a syllabus item of their own (a short topic line such as "SQL"
        # or "Introduction to Python") or in their title, ranked by how many such items they have. A mention inside a
        # long objective sentence ("students employing computational techniques ... Python") does not count: that
        # course uses the skill, it does not teach it. Shown as inferred, never as a stated mapping (RAG audit, L14).
        tried.append("course_text")
        rows, _ = rt.reader.rows(
            "WITH q AS (SELECT plainto_tsquery('english', %s) AS q), c AS (SELECT cc.*, (SELECT count(*) FROM "
            "  jsonb_array_elements_text(CASE WHEN jsonb_typeof(cc.topics) = 'array' THEN cc.topics ELSE '[]' END) t "
            "  WHERE array_length(regexp_split_to_array(trim(t), '\\s+'), 1) <= %s AND to_tsvector('english', t) @@ q.q) "
            "  + CASE WHEN to_tsvector('english', coalesce(cc.title, '')) @@ q.q THEN 2 ELSE 0 END AS hits "
            "  FROM kb.v_course_card cc, q WHERE numnode(q.q) > 0) "
            "SELECT code AS course_code, hits::real AS weight, title, credits, offered_in, prereq_expr, prereq_edges, "
            "prereq_text, prereq_none_stated, in_engine_kb, dept, source_type, source_url, ingest_run_id, as_of_semester, "
            "code FROM c WHERE hits > 0 ORDER BY hits DESC, code LIMIT %s",
            (ent.label, int(config.get("fallback.topic_item_max_words")), int(config.get("fallback.course_text_max"))),
            cap=50)
        from_text = bool(rows)
    if not rows:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have a course that teaches {ent.label}.",
                       tried=tried)
    ctx = rt.ctx
    have = set(ctx.completed) | set(ctx.current)

    floor = float(config.get("fallback.own_dept_min_weight") or 0)
    skill_words = _plain_words(ent.label)
    skill_key = "".join(skill_words)

    def key(r: dict[str, Any]) -> tuple:
        mine = r["code"] in ctx.plan_terms or r["code"] in ctx.current
        # an own-department course with only a weak workbook link (CHE668 at 0.07 for machine learning) must not
        # outrank a course that mainly teaches the skill (CS685 at 0.67); no weight (rubric only) counts as strong
        strong = r["weight"] is None or r["weight"] >= floor
        own_dept = strong and (r.get("dept") or "").upper() == (ctx.dept or "").upper()
        # The weight is the skill's SHARE of the course's topics, so a broad course is diluted (CS771 Introduction to
        # Machine Learning: 3 of 16 topics, 0.19) below a stray link in a narrow one (MTH662 Chevalley Groups: 1 of
        # 4, 0.25). Before the weight: the title names the skill, own department, a link the curated course-skill
        # map (rubric) states, an introductory course (D149).
        words = _plain_words(r.get("title") or "")
        named = len(skill_key) >= 4 and _names_skill(skill_words, words)
        intro = named and _is_intro(words)
        return (not mine, not r["in_engine_kb"], not named, not own_dept, not r.get("curated"), not intro,
                -(r["weight"] or 0), r["code"])
    rows.sort(key=key)
    k = 5
    cards = []
    for r in rows[:k]:
        groups, _ = prereq_groups(r)
        ok, missing = eligibility(groups, have)
        title = title_case(r["title"])
        status = ("you've done it" if r["code"] in ctx.completed else "you're taking it now" if r["code"] in ctx.current
                  else f"in your plan for {term_label(ctx.plan_terms[r['code']])}" if r["code"] in ctx.plan_terms
                  else "you can take it" if groups and ok else f"needs {join_or(missing, 'and')} first" if groups
                  else None)
        s = f"{r['code']} {title}" + (f" ({status})" if status else "")
        cards.append(FactCard(fact_id=f"kb:teaches:{r['code']}:{ent.entity_ref}", entity_ref=f"course:{r['code']}",
                              entity_type="course", fields={"code": r["code"], "title": title, "status": status},
                              personal=Personal(eligible=ok if groups else None, missing_prereqs=missing,
                                                completed=r["code"] in ctx.completed,
                                                in_plan_term=ctx.plan_terms.get(r["code"])),
                              text=s + ".", source=source_of(r, "course description" if from_text else "course skill map"),
                              flags=["inferred"] if from_text else []))
    n = len(rows)
    if from_text:
        return ToolOut(cards=cards, lead=f"No course is mapped to {ent.label} as a skill; {n} course"
                       f"{'s' if n != 1 else ''} list it in their syllabus:", tried=tried)
    return ToolOut(cards=cards, lead=f"{n} course{'s' if n != 1 else ''} in my data teach {ent.label}"
                   + (f"; the {len(cards)} closest to you:" if n > len(cards) else ":"),
                   truncated={"shown": len(cards), "total": n} if n > len(cards) else None, tried=tried)


def where_taught(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Where a topic is covered: the courses that own it, resources that cover it, the roadmap it belongs to; for a
    roadmap topic with no course, the courses that teach the skill of the same name.

    Plans: DESCRIBE (topic), WHO_TEACHES (topic), WHERE_TAUGHT (topic, skill). A skill goes to
    ``courses_for_skill`` and a course to ``course_card``.
    Reads: the topic's members (owner course or goal), kb.v_course_card, kb.v_goal, kb.v_resource; with no owner
    course, the courses kb.concept_link ties to the topic (D92), then the skill of the same name.
    Empty: NOT_IN_KB. It returns no explanation of the topic: the composer gives the short overview (SP-DM-COMPOSE
    v2 rule 4). An ambiguous topic ("entropy", Q24) never reaches it.
    """
    assert ent is not None
    if ent.entity_type == "skill":
        out = courses_for_skill(rt, ent, args)
        if out.cards and args.get("explain"):
            # "thermo ka second law samjha do" asks for an explanation, not a 17-course list (sim 4 Q17): name the
            # three closest courses in one line; the composer gives the explanation itself
            out.cards = out.cards[:3]
            out.truncated = None
            out.lead = f"{ent.label} is taught in:"
        return out
    if ent.entity_type == "course":
        return course_card(rt, ent, args)
    members = ent.detail.get("members") or [{"id": ent.entity_ref.split(":", 1)[1], "owner_kind": "course",
                                             "owner": None}]
    courses = sorted({m["owner"] for m in members if m.get("owner_kind") == "course" and m.get("owner")})
    goals = sorted({m["owner"] for m in members if m.get("owner_kind") == "goal" and m.get("owner")})
    where: list[str] = []
    if courses:
        rows, _ = rt.reader.rows("SELECT code, title FROM kb.v_course_card WHERE code = ANY(%s) ORDER BY code",
                                 (courses,))
        where += [f"{r['code']} {title_case(r['title'])}" for r in rows]
    goal_names: list[str] = []
    if goals:
        rows, _ = rt.reader.rows("SELECT name FROM kb.v_goal WHERE goal_id = ANY(%s) ORDER BY name", (goals,), cap=5)
        goal_names = [r["name"] for r in rows]
    ids = [m["id"] for m in members]
    res, _ = rt.reader.rows("SELECT title FROM kb.v_resource WHERE covers @> ANY(ARRAY(SELECT jsonb_build_array("
                            "jsonb_build_object('topic_id', t)) FROM unnest(%s::text[]) t)) ORDER BY title",
                            (ids,), cap=3)
    parts = []
    if where:
        parts.append(f"is covered in {join_or(where, 'and')}")
    also = ""
    if res:  # resources are not courses: their own sentence, so a reply never lists a lab manual as a course (sim 3 Q8)
        also = f" Also see these resources: {join_or([r['title'] for r in res], 'and')}."
    if goal_names and not where:
        parts.append(f"is part of the {join_or(goal_names[:2], 'and')} roadmap{'s' if len(goal_names) > 1 else ''}")
    if not where:  # no owner course: the courses the crosswalk ties to this topic (D92)
        codes = linked_ids(rt, ent.entity_ref, "course", 3)
        if codes:
            rows, _ = rt.reader.rows("SELECT code, title FROM kb.v_course_card WHERE code = ANY(%s)", (codes,))
            names = {r["code"]: f"{r['code']} {title_case(r['title'])}" for r in rows}
            where = [names[c] for c in codes if c in names]
            if where:
                parts.insert(0, f"is covered in {join_or(where, 'and')}")
    if not where and rt.resolve is not None:  # a roadmap topic: the courses that teach the skill of that name
        sk = rt.resolve(ent.label, ["skill"], type_priority=["skill"])
        if sk.decision == "RESOLVED":
            cs = courses_for_skill(rt, sk.candidates[0], args)
            names = [c.fields["code"] + " " + c.fields["title"] for c in cs.cards[:3]]
            if names:
                where = names
                parts.insert(0, f"is covered in {join_or(names, 'and')}")
    if not parts and not also:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't know where {ent.label} is taught.")
    label = ent.label[:1].upper() + ent.label[1:]
    s = (f"{label} " + ", and ".join(parts) + "." if parts else f"I don't have a course for {ent.label}.") + also
    return ToolOut(cards=[FactCard(fact_id=f"kb:where:{ent.entity_ref}", entity_ref=ent.entity_ref,
                                   entity_type="topic", fields={"topic": ent.label, "where": join_or(where, "and")},
                                   text=s, source={"label": "course topics"})])


def course_topics(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """A course's syllabus topics in order, up to eight: what "what does CHE221 cover" asks for. ``skills_taught``
    gives the skills it builds; this gives what is actually taught (sim 3 Q5 answered with three skills only).

    Plans: TEACHES (course).
    Reads: kb.v_topic where the owner is the course, in topic id order.
    Empty: silent when the course has no topic list (``skills_taught`` still answers).
    """
    assert ent is not None
    code = ent.entity_ref.split(":", 1)[1]
    rows, _ = rt.reader.rows("SELECT topic_id, title, source_type, source_url, ingest_run_id, as_of_semester "
                             "FROM kb.v_topic WHERE owner_kind = 'course' AND owner_id = %s ORDER BY topic_id",
                             (code,), cap=60)
    if not rows:
        return ToolOut()
    k = 8
    names = [r["title"] for r in rows[:k]]
    more = f" (and {len(rows) - k} more)" if len(rows) > k else ""
    title = title_case(ent.label.split(" ", 1)[1]) if " " in ent.label else ""
    s = f"{code}{' ' + title if title else ''} covers: {'; '.join(names)}{more}."
    return ToolOut(cards=[FactCard(fact_id=f"kb:topics_of:{code}", entity_ref=ent.entity_ref, entity_type="course",
                                   fields={"code": code, "topics": "; ".join(names), "n": str(len(rows))},
                                   text=s, source=source_of(rows[0], "course syllabus"))],
                   truncated={"shown": min(k, len(rows)), "total": len(rows)} if len(rows) > k else None)


def topic_courses(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """The courses that teach a topic's skill, ranked for the student: answers "which courses teach reaction
    kinetics" when the words resolve to one topic of one course. ``where_taught`` names only that topic's owner
    (CHE604M); the skill reaches CHE331 and the other courses that teach it (sim 3 Q8).

    Plans: WHO_TEACHES (topic).
    Reads: kb.v_topic.teaches (the topic's strongest skill), then ``courses_for_skill``.
    Empty: silent when the topic names no skill.
    """
    assert ent is not None
    tid = ent.entity_ref.split(":", 1)[1]
    rows, _ = rt.reader.rows("SELECT teaches FROM kb.v_topic WHERE topic_id = %s", (tid,))
    teaches = sorted(((t.get("weight") or 0, t["skill_id"]) for t in (rows[0]["teaches"] or []) if t.get("skill_id")),
                     reverse=True) if rows else []
    if not teaches:
        return ToolOut()
    sk = _skill_names(rt, [teaches[0][1]])
    skill = Candidate(entity_ref=f"skill:{teaches[0][1]}", entity_type="skill",
                      label=sk.get(teaches[0][1], ent.label), score=1.0, method="reference")
    out = courses_for_skill(rt, skill, args)
    if out.cards:
        out.lead = f"Courses that teach {ent.label} (through {skill.label}):"
    return out


# ---------------------------------------------------------------- goals, gaps, paths
def _goal_row(rt: Runtime, gid: str) -> Optional[dict[str, Any]]:
    rows, _ = rt.reader.rows("SELECT * FROM kb.v_goal WHERE goal_id = %s", (gid,))
    return rows[0] if rows else None


def _skill_names(rt: Runtime, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows, _ = rt.reader.rows("SELECT skill_id, name FROM kb.v_skill WHERE skill_id = ANY(%s)", (ids,), cap=300)
    return {r["skill_id"]: r["name"] for r in rows}


def goal_requirements(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """What a goal needs: its essential skills and the ones that also count; for a goal with no skill profile, its
    roadmap (``goal_path``).

    Plans: DESCRIBE (goal), REQUIRES (goal).
    Reads: kb.v_goal requirements, kb.v_skill for names.
    Empty: NOT_IN_KB for an unknown goal.
    """
    assert ent is not None
    gid = ent.entity_ref.split(":", 1)[1]
    row = _goal_row(rt, gid)
    if row is None:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have the goal {ent.label} in my data.")
    reqs = row.get("requirements") or []
    if reqs:
        names = _skill_names(rt, [r["skill_id"] for r in reqs])
        ess = [names.get(r["skill_id"], r["skill_id"]) for r in reqs if r.get("essential")]
        other = [names.get(r["skill_id"], r["skill_id"]) for r in reqs if not r.get("essential")]
        s = f"{row['name']} needs {join_or(ess, 'and')} as essential skills" + (
            f", and also counts {join_or(other, 'and')}" if other else "") + "."
        return ToolOut(cards=[FactCard(fact_id=f"kb:goal:{gid}", entity_ref=ent.entity_ref, entity_type="goal",
                                       fields={"goal": row["name"], "essential": join_or(ess, "and"),
                                               "n_essential": str(len(ess))},
                                       text=s, source=source_of(row, "goal profiles"))])
    path = goal_path(rt, ent, args)
    if path.cards:
        path.cards[0].text = f"{row['name']}: " + path.cards[0].text
    return path


def gap_for_goal(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """How far the student is from a goal: essential skills at the mastery bar versus total, and the three furthest
    behind. A goal with no skill profile gets its roadmap with a "no test evidence yet" note.

    Plans: GAP (goal); also called by ``career_gap``.
    Reads: kb.v_goal, the student's mastery from the context, ``cards.mastery_bar`` from config.
    Empty: NOT_IN_KB for an unknown goal.
    A goal the student named but does not have reaches it from the ASK_ME goal-status path too (sim 3 Q12); the
    card then says it is not one of their goals.
    """
    assert ent is not None
    gid = ent.entity_ref.split(":", 1)[1]
    row = _goal_row(rt, gid)
    if row is None:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have the goal {ent.label} in my data.")
    reqs = [r for r in (row.get("requirements") or []) if r.get("essential")]
    if not reqs:
        out = goal_path(rt, ent, args)
        for c in out.cards:
            c.text += " I don't have test evidence on these topics yet, so I can't measure how far you are."
            c.flags.append("no_evidence")
        return out
    names = _skill_names(rt, [r["skill_id"] for r in reqs])
    bar = float(config.get("cards.mastery_bar"))
    ready, behind = [], []
    for r in reqs:
        m = rt.ctx.mastery.get(r["skill_id"])
        (ready if m is not None and m >= bar else behind).append((names.get(r["skill_id"], r["skill_id"]), m,
                                                                   r["skill_id"]))
    behind.sort(key=lambda x: (x[1] if x[1] is not None else -1))
    s = f"For {row['name']} you are at target on {len(ready)} of {len(reqs)} essential skills"
    if behind:
        s += "; furthest behind on " + join_or([n for n, _, _ in behind[:3]], "and")
    s += "."
    hours_behind = None
    if behind:  # V2 skill-to-hours: the lecture time that builds the skills furthest behind (absent when unmapped)
        try:
            from . import skill_hours as sh
            got = sh.hours_for(rt.reader, [sid for _, _, sid in behind[:3]])
        except Exception:  # noqa: BLE001  view not migrated yet: the card stands without hours
            got = {}
            try:
                rt.reader.conn().rollback()
            except Exception:  # noqa: BLE001
                pass
        if got:
            hours_behind = round(sh.union_hours(rt.reader, list(got))[0] if len(got) > 1
                                 else next(iter(got.values())).hours, 1)  # shared lectures counted once
            s += f" About {num(hours_behind)} hours of lecture video cover " + (
                "them." if len(got) > 1 else f"{names.get(next(iter(got)), next(iter(got)))}.")
    if rt.ctx.goal_refs and gid not in rt.ctx.goal_refs:  # sim 3 Q12: say it is not a goal yet, and offer to add it
        s += f" {row['name']} isn't one of your goals yet; I can add it so your plan tracks it."
    return ToolOut(cards=[FactCard(fact_id=f"st:gap:{gid}", entity_ref=ent.entity_ref, entity_type="goal",
                                   fields={"goal": row["name"], "ready": str(len(ready)), "total": str(len(reqs)),
                                           "behind": join_or([n for n, _, _ in behind[:3]], "and"),
                                           **({"video_hours_behind": hours_behind} if hours_behind else {})},
                                   personal=Personal(gap=round(1 - len(ready) / len(reqs), 2)),
                                   text=s, source={"label": "your mastery and the goal profile"})])


def goal_path(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """A goal's roadmap: the first topics in order and how many there are in all.

    Plans: PATH (goal); also the fallback of ``goal_requirements`` and ``gap_for_goal``.
    Reads: kb.v_goal_path (hard and suggested waves).
    Empty: NOT_IN_KB when the goal has neither a roadmap nor requirements.
    """
    assert ent is not None
    gid = ent.entity_ref.split(":", 1)[1]
    rows, _ = rt.reader.rows("SELECT title, hard_wave, suggested_wave FROM kb.v_goal_path WHERE goal_id = %s "
                             "ORDER BY coalesce(hard_wave, suggested_wave), suggested_wave, title", (gid,), cap=60)
    if not rows:
        g = _goal_row(rt, gid)
        if g and g.get("requirements"):
            return goal_requirements(rt, ent, args)
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have a roadmap for {ent.label} yet.")
    first = [r["title"] for r in rows[:3]]
    nxt = [r["title"] for r in rows[3:6]]
    s = f"the roadmap starts with {join_or(first, 'and')}" + (f", then {join_or(nxt, 'and')}" if nxt else "") + \
        f" ({len(rows)} topics in all)."
    return ToolOut(cards=[FactCard(fact_id=f"kb:path:{gid}", entity_ref=ent.entity_ref, entity_type="goal",
                                   fields={"first": join_or(first, "and"), "n_topics": str(len(rows))},
                                   text=s[0].upper() + s[1:], source={"label": "goal roadmap workbook"})])


def template_status(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Credits the student still needs, per programme slot (core, electives, ...), and the total.

    Plans: REMAINING (no entity).
    Reads: ``ctx.remaining_slot_credits`` from the student context only, never the database, so it is as fresh as
    the engine record the context was built from.
    Empty: NOT_IN_KB when the record has no remaining-credit data.
    Known gaps (tool review 2026-12-02): Q23 answered in 0.1 ms from the context; a stale or partial engine record
    gives a wrong total with no warning.
    """
    rem = {k: v for k, v in (rt.ctx.remaining_slot_credits or {}).items() if v}
    if not rem:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text="I don't have your remaining credit requirements.")
    parts = [f"{num(v)} {k}" for k, v in sorted(rem.items())]
    total = sum(float(v) for v in rem.values())
    s = f"You still need {num(total)} credits: {join_or(parts, 'and')}."
    return ToolOut(cards=[FactCard(fact_id="st:remaining", entity_ref="student:remaining", entity_type="template",
                                   fields={"total": num(total), **{k: num(v) for k, v in rem.items()}},
                                   text=s, source={"label": "your programme record"})])


def programme_total(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """The credits the student's programme needs to graduate, and what is left, for a rule question about the
    degree total. Adds to ``rule_lookup``: the rulebook states the rule, the programme record holds the number.

    Plans: RULE (no entity; only when the model chose ``rule_topic="degree_total"``).
    Reads: kb.programme (live row for ``ctx.programme_id``) and ``ctx.remaining_slot_credits``.
    Empty: silent (no card) for any other rule question or an unknown programme. Before D92 the RULE plan never
    read the programme record, so "how many credits do I need to graduate" got rule text with no number.
    """
    if args.get("rule_topic") != "degree_total" or not rt.ctx.programme_id:
        return ToolOut()
    rows, _ = rt.reader.rows("SELECT id, name, total_credits_required, source_type, source_url, ingest_run_id, "
                             "as_of_semester FROM kb.programme WHERE id = %s AND invalid_at IS NULL",
                             (rt.ctx.programme_id,))
    if not rows:
        return ToolOut()
    r = rows[0]
    left = sum(float(v) for v in (rt.ctx.remaining_slot_credits or {}).values() if v)
    s = f"Your programme ({r['name']}) needs {num(r['total_credits_required'])} credits to graduate" + (
        f"; you still need {num(left)}." if left else ".")
    return ToolOut(cards=[FactCard(fact_id=f"st:programme:{r['id']}", entity_ref=f"programme:{r['id']}",
                                   entity_type="template",
                                   fields={"programme": r["name"], "total": num(r["total_credits_required"]),
                                           **({"remaining": num(left)} if left else {})},
                                   text=s, source=source_of(r, "programme template"))])

# ---------------------------------------------------------------- rules (kb.rule, compiled by the recommender; D35)
_STOPW = set("a an and or the of to in on for with at by from is are be it can i my me do does what how many much "
             "which when who you your we need take get have semester sem course courses".split())


def _rule_hybrid(q: str, lex: dict[str, float], rules: dict[str, Any]) -> list[str]:
    """Lexical rule hits (overlap >= 0.8), plus rules close in meaning to the question (D84). The top vector hit
    alone is often wrong ("bunk classes" -> the exchange-semester rule at 0.48), so a vector-only rule needs the
    rule floor and must sit within ``rule_band`` of the best, and at most three are shown for the reply to choose."""
    from orchestrator.retrieval import hybrid
    h = hybrid.current()
    cos: dict[str, float] = {}
    if h is not None and h.bank is not None and q.strip():
        try:
            vecs = {rid: v for rid, v in h.bank.rules().items() if rid in rules}
            cos = hybrid.cosines(h.qvec(q), vecs)  # type: ignore[assignment]
        except Exception:  # noqa: BLE001  vectors unreadable: the lexical leg alone, as before
            cos = {}
    vmin = float(hybrid.cfg("rule_min"))
    best = max((c for c in cos.values() if c >= vmin), default=None)
    if best is not None:
        band = float(hybrid.cfg("rule_band"))
        cos = {r: c for r, c in cos.items() if c >= best - band}
    ranked = [rid for rid, _ in hybrid.fuse(lex, cos, 0.8, vmin)]
    return ranked[:2] if best is None else ranked[:3]


# rule topics the model can name -> UG-manual rule ids whose text answers them (formalized or not)
RULE_TOPICS: dict[str, list[str]] = {
    "max_credits": ["6.1.5-MAX-LOAD"], "min_credits": ["6.1.5-MIN-LOAD"], "failed_or_repeat": ["FAQ7-REPEAT-FAILED"],
    "summer": ["6.1.6-SUMMER-MAX", "6.1.6-SUMMER-ELIGIBILITY"], "drop_course": ["6.1.3-DROP-LIMIT"],
    "prerequisites": ["6.1.1-PREREQ"], "degree_duration": ["8.1-MAX-DURATION", "8.1-MIN-DURATION"],
    "probation_warning": ["9.2-AVOID-WARNING", "9.3-AVOID-PROBATION"], "branch_change": ["10.1.1-BC-WHEN"],
    "dual_degree": ["10.2.1-DD-ELIGIBILITY", "10.2.2-DD-WHEN"], "double_major": ["10.3.1-DM-ELIGIBILITY"],
    "minor": ["10.4.1-MINOR-DEPT", "10.4.2-MINOR-WHEN"], "exchange": ["11.5-EXCHANGE-ELIGIBILITY", "11.5-EXCHANGE-LIMIT"],
    "semester_leave": ["11.3-TEMP-WITHDRAWAL"], "degree_total": [],  # degree_total: the programme record answers (programme_total)
}


def rule_lookup(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Academic rules that answer a question, at most three, each quoted with its rulebook source; the max-load rule
    adds the student's own credit limit. Ladder (D91): the question is first expanded with the rulebook's words
    (``rule_synonyms``: "courses" -> credits, "fail" -> failed, repeat), then three rungs each score every rule and
    none gates the others: the rules of the topic the model named (``rule_topic``, +1.0), shared stemmed words weighted by how rare they are in the rulebook (two at least), and
    closeness in meaning (``_rule_hybrid``, D84). Rules scoring
    0.5 or more are kept.

    Plans: RULE (no entity). ``args['question']`` is the student's question.
    Reads: ``kb.ug_rules`` (kb.rule, compiled by the recommender) and rule vectors when hybrid search is on.
    Empty: NOT_INGESTED_YET when no rules are loaded; NOT_IN_KB with "the academic office would know".
    Known gaps: totals that live in the programme template ("credits to graduate") are not rules; the RULE plan
    does not read the template yet (lookup_reach.json marks it).
    """
    kb = rt.kb
    rules = getattr(kb, "ug_rules", {}) or {}
    q = str(args.get("question") or "")
    if not rules:
        return ToolOut(empty_reason="NOT_INGESTED_YET", empty_text="I don't have the academic rules loaded yet.")
    qx = expand_rule_question(q)
    curated = RULE_TOPICS.get(str(args.get("rule_topic") or ""), [])
    # every rung scores; none gates the others (D91)
    qt = _rule_words(qx)
    words, idf = _rule_index(rules)
    lex: dict[str, float] = {}
    for rid, rt_ in words.items():
        shared = qt & rt_
        if qt and len(shared) >= 2:  # one shared word matched attendance to a graduation rule: two at least
            # a rare word ("minor", "graduate", "least") counts for more than "credit", which half the rules say
            lex[rid] = sum(idf[w] for w in shared) / sum(idf.get(w, max(idf.values(), default=1.0)) for w in qt)
    fused = _rule_hybrid(qx, lex, rules)
    score: dict[str, float] = {}
    for rid in curated:  # a hand-checked mapping, chosen by the model from the topic list: it leads
        score[rid] = score.get(rid, 0.0) + 1.0
    for rid, v in lex.items():
        score[rid] = score.get(rid, 0.0) + v
    for i, rid in enumerate(fused):
        score[rid] = score.get(rid, 0.0) + 0.3 * (1 - i / max(len(fused), 1))
    tried = ["topic", "shared_words", "meaning"]
    # 0.5: a topic hit, or two shared words carrying half the question's weight; below that stays silent
    # ("minimum attendance requirement" shares two words with a credit rule at 0.42 and must say it has no rule)
    ids = [rid for rid, v in sorted(score.items(), key=lambda kv: -kv[1]) if v >= 0.5]
    if not ids:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text="I don't have a rule about that in my data. "
                                                            "The academic office would know.", tried=tried)
    cards = []
    for rid in ids[:3]:
        r = rules[rid]
        s = f"{r.text} ({r.source})."
        if rid == "6.1.5-MAX-LOAD" and getattr(kb, "ug_parameters", None) and rt.ctx.cpi is not None:
            prm = kb.ug_parameters
            lim = prm["overload_max_credits"] if rt.ctx.cpi >= prm["overload_cpi"] else prm["max_credits"]
            s += f" With your CPI of {rt.ctx.cpi:g}, your limit is {lim} credits a semester."
        cards.append(FactCard(fact_id=f"ug:{rid}", entity_ref=f"rule:{rid}", entity_type="rule",
                              fields={"rule": rid, "source": r.source}, text=s,
                              source={"label": "UG rulebook", "source_type": "institute", "as_of": r.source}))
    return ToolOut(cards=cards, tried=tried)


def _rule_words(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[a-z]{3,}", (text or "").lower()) if w not in _STOPW}


_RULE_INDEX: dict[int, tuple[dict[str, set[str]], dict[str, float]]] = {}


def _rule_index(rules: dict[str, Any]) -> tuple[dict[str, set[str]], dict[str, float]]:
    """Each rule's word set and each word's inverse document frequency over the rulebook, kept per rulebook."""
    key = id(rules)
    if key not in _RULE_INDEX:
        import math
        words = {rid: _rule_words(r.text) for rid, r in rules.items()}
        df: dict[str, int] = {}
        for ws in words.values():
            for w in ws:
                df[w] = df.get(w, 0) + 1
        n = max(len(words), 1)
        _RULE_INDEX.clear()
        _RULE_INDEX[key] = (words, {w: math.log(1 + n / c) for w, c in df.items()})
    return _RULE_INDEX[key]


def _stem(w: str) -> str:
    """A light suffix strip so "repeat" meets "repeated" and "fail" meets "failed" (no dependency, rules only)."""
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[: -len(suf)]
    return w


def expand_rule_question(q: str) -> str:
    """The question plus the rulebook's words for the student's words (``retrieval.rule_synonyms``, D91):
    "how many courses can I take" also says "credits", so the credit-load rules match."""
    syn = config.get("rule_synonyms") or {}
    extra = [w for t in re.findall(r"[a-z]+", (q or "").lower()) for w in syn.get(t, [])]
    return q + (" " + " ".join(dict.fromkeys(extra)) if extra else "")


# ---------------------------------------------------------------- skills and the student
def mastery_for_skill(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """The student's estimated mastery of one skill, as a percentage.

    Plans: GAP (skill).
    Reads: ``ctx.mastery`` (engine estimate from tests and evidence).
    Empty: NOT_IN_KB with an offer of a short test when there is no evidence.
    """
    assert ent is not None
    ids = _members(ent)
    m = next((rt.ctx.mastery[i] for i in ids if i in rt.ctx.mastery), None)
    if m is None:
        return ToolOut(empty_reason="NOT_IN_KB",
                       empty_text=f"I don't have any evidence on {ent.label} for you yet. A short test would give one.")
    s = f"Your estimated mastery of {ent.label} is {round(m * 100)}%."
    return ToolOut(cards=[FactCard(fact_id=f"st:mastery:{ent.entity_ref}", entity_ref=ent.entity_ref,
                                   entity_type="skill", fields={"skill": ent.label, "mastery": f"{round(m * 100)}%"},
                                   personal=Personal(mastery=m), text=s, source={"label": "your assessments"})])


def resources_for(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Study resources for a skill, topic or placement track: up to five, with provider and whether they count for
    credit.

    Plans: RESOURCES (skill, topic).
    Reads: kb.v_resource, kb.concept_link. Ladder (D91, D92): ``link`` (``covers`` names the entity or a member
    topic), then ``skill_topics`` (for a skill, the resources of topics that teach it), then ``crosswalk`` (resources
    the concept crosswalk links by name or meaning), then ``title`` (every content word of the label in the title,
    and the provider when the question names one, e.g. NPTEL). Review 2 Q14 found nothing because only the first
    two existed and sk_mass_transfer has no links.
    Empty: NOT_IN_KB after all four rungs.
    """
    assert ent is not None
    ids = _members(ent)
    own = ent.entity_ref.split(":", 1)[1]
    cols = ("resource_id, title, provider, format, credit_eligible, url, resource_list, source_type, source_url, "
            "ingest_run_id, as_of_semester")
    q = str(args.get("question") or "")
    prov = re.search(r"\b(nptel|ocw|mit|youtube|coursera|swayam)\b", q, re.I)

    def by_link() -> list[dict[str, Any]]:  # covers holds topic objects ({topic_id}) or track ids
        rows, _ = rt.reader.rows(
            f"SELECT {cols} FROM kb.v_resource WHERE covers ?| %s OR EXISTS (SELECT 1 FROM "
            "jsonb_array_elements(CASE WHEN jsonb_typeof(covers) = 'array' THEN covers ELSE '[]'::jsonb END) e "
            "WHERE jsonb_typeof(e) = 'object' AND e ->> 'topic_id' = ANY(%s)) ORDER BY resource_list, title",
            ([*ids, own], [*ids, own]), cap=10)
        return rows

    def by_skill_topics() -> list[dict[str, Any]]:  # a skill: the resources of the topics that teach it
        if ent.entity_type != "skill":
            return []
        rows, _ = rt.reader.rows(
            "SELECT DISTINCT r.resource_id, r.title, r.provider, r.format, r.credit_eligible, r.url, r.resource_list, "
            "r.source_type, r.source_url, r.ingest_run_id, r.as_of_semester FROM kb.v_resource r, "
            "jsonb_array_elements(r.covers) e JOIN kb.v_topic t ON t.topic_id = e ->> 'topic_id' "
            "WHERE jsonb_typeof(e) = 'object' AND EXISTS (SELECT 1 FROM jsonb_array_elements("
            "coalesce(t.teaches, '[]'::jsonb)) tt WHERE tt ->> 'skill_id' = ANY(%s)) ORDER BY r.title", (ids,), cap=10)
        return rows

    def by_title() -> list[dict[str, Any]]:  # no link at all: every content word of the label in the title
        words = title_words(ent.label)
        if not words:
            return []
        conds = " AND ".join(["title ILIKE %s"] * len(words))
        params: list[Any] = [f"%{w}%" for w in words]
        if prov:
            conds += " AND (provider ILIKE %s OR title ILIKE %s)"
            params += [f"%{prov.group(1)}%", f"%{prov.group(1)}%"]
        rows, _ = rt.reader.rows(f"SELECT DISTINCT ON (title) {cols} FROM kb.v_resource WHERE {conds} "
                                 "ORDER BY title, resource_id", tuple(params), cap=10)
        return rows

    def by_crosswalk() -> list[dict[str, Any]]:  # linked by name or meaning in kb.concept_link (D92)
        ids = linked_ids(rt, ent.entity_ref, "resource")
        if not ids:
            return []
        rows, _ = rt.reader.rows(f"SELECT {cols} FROM kb.v_resource WHERE resource_id = ANY(%s)", (ids,), cap=20)
        order = {i: n for n, i in enumerate(ids)}
        return sorted(rows, key=lambda r: order.get(r["resource_id"], 99))

    # sim 3 Q9: "NPTEL videos on mass transfer" listed one NPTEL reading three times (one row per topic it covers)
    # and a non-NPTEL video. The medium and provider the student named now filter every rung; when nothing passes
    # both, they are relaxed one at a time and the lead says so, instead of silently listing something else.
    want_video = bool(re.search(r"\b(videos?|lectures?|playlists?|watch)\b", q, re.I))
    pname = prov.group(1).lower() if prov else None

    def keep(r: dict[str, Any], video: bool, provider: Optional[str]) -> bool:
        if video and (r.get("format") or "").upper() != "VIDEO":
            return False
        return not provider or provider in f"{r.get('provider') or ''} {r.get('title') or ''}".lower()

    rungs = [("link", by_link), ("skill_topics", by_skill_topics), ("crosswalk", by_crosswalk), ("title", by_title)]
    asked = [x for x in ("video" if want_video else None, pname) if x]
    tries = [(want_video, pname), (False, pname), (want_video, None), (False, None)]
    rows, tried, used = [], [], (False, None)
    for v, p in dict.fromkeys(tries):  # strictest first, each combination once
        rows, t = ladder([(n, (lambda f=f, v=v, p=p: [r for r in f() if keep(r, v, p)])) for n, f in rungs])
        tried += [f"{n}{'+video' if v else ''}{'+' + p if p else ''}" for n in t]
        if rows:
            used = (v, p)
            break
    if not rows:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have resources for {ent.label} in my data.",
                       tried=tried)
    seen: set[tuple[str, str]] = set()
    uniq = []
    for r in rows:  # the same resource is stored once per topic it covers
        k = (re.sub(r"\W+", " ", r["title"]).strip().lower(), (r.get("provider") or "").lower())
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    cards = []
    for r in uniq[:5]:
        extra = ", counts for credit" if r.get("credit_eligible") else ""
        url = (r.get("url") or "").strip()
        s = f"{r['title']}" + (f" ({r['provider']}{extra})" if r.get("provider") else "") + \
            (f": {url}" if url else "") + "."
        cards.append(FactCard(fact_id=f"kb:resource:{r['resource_id']}", entity_ref=f"resource:{r['resource_id']}",
                              entity_type="resource", fields={"title": r["title"], "provider": r.get("provider"),
                                                              "format": r.get("format"), "url": url or None},
                              text=s, source=source_of(r, "resources")))
    what = " ".join(x for x in (used[1].upper() if used[1] else None, "videos" if used[0] else "resources") if x)
    lead = f"{what[:1].upper()}{what[1:]} for {ent.label}:"
    missing = [x for x, ok in (("video", used[0]), (pname, used[1])) if x in asked and not ok]
    if missing:
        named = " ".join(m.upper() if m == pname else m for m in [pname, "video"] if m in missing or m in asked)
        lead = f"I don't have {named}s for {ent.label} in my data; the closest I have:"
    flags = ["NO_LINKS"] if not any(c.fields["url"] for c in cards) else []
    if flags:
        lead = lead[:-1] + " (links for these aren't in my data yet):"
    return ToolOut(cards=cards, lead=lead, tried=tried, flags=flags)


def _first_sentence(text: str, cap: int) -> str:
    s = " ".join(str(text or "").split())
    m = re.match(r"(.+?[.!?])(\s|$)", s)
    s = m.group(1) if m and len(m.group(1)) >= 40 else s
    return s if len(s) <= cap else s[:cap].rsplit(" ", 1)[0].rstrip(",;:") + "..."


def material_search(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Lectures from the course material that cover the question: lecture, course, the gist of what it covers and
    its video link, best first (fused search, D110).

    Plans: WHERE_TAUGHT (topic, skill, course, none), RESOURCES (skill, topic, none), DESCRIBE (topic),
    MATERIAL (topic, skill, course, none).
    Reads: kb.v_material, kb.nptel_topic_link, kb.nptel_embedding through orchestrator/retrieval/fusion.py: four
    candidate lists (the entity's topic links, full-text, vectors, one graph hop) fused by rank, then a relevance
    gate in code. No model call; the question's embedding is the cached one entity resolution already made.
    Empty: NOT_IN_KB when no lecture has evidence from a matching leg (never a guess).
    """
    from . import fusion, hybrid
    q = str(args.get("question") or "")
    h = hybrid.current()
    model = rt.model
    if h is not None and h.embedder is not None:
        qvec = h.qvec
        model = h.embedder.model or model
    elif rt.embedder is not None:
        def qvec(text: str) -> Any:
            if hybrid.too_short(text):
                return None
            try:
                return hybrid._unit(rt.embedder([text])[0])
            except Exception:  # noqa: BLE001  provider down: the other legs answer
                return None
    else:
        qvec = None
    res = fusion.search(rt.reader, q, ent, qvec=qvec, model=model, embed_text=args.get("turn_text"))
    if not res.rows:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text="The lecture material I have doesn't cover that.",
                       trace=res.trace)
    cap = int(fusion.cfg("summary_chars"))
    cards = []
    for r in res.rows:
        course = title_case(r.get("course_title")) or r["course_id"]
        url = (r.get("video_url") or "").strip()
        gist = _first_sentence(r.get("summary") or "", cap)
        text = f"Lecture {r['lecture_number']} of {course}: {r['title']}." + (f" {gist}" if gist else "") + \
            (f" Video: {url}" if url else "")
        cards.append(FactCard(
            fact_id=f"kb:material:{r['material_id']}", entity_ref=f"lecture:{r['material_id']}", entity_type="lecture",
            fields={"title": r["title"], "course": course, "lecture": r["lecture_number"], "url": url or None,
                    "summary": gist or None},
            text=text, source=source_of(r, "course material"), rank_score=float(r["rrf"]),
            flags=[] if set(r["via"]) - {"graph"} else ["rough_match"]))
    # the entity names the list only when its topic links backed a pick: a wrongly resolved entity ("heat exchanger
    # design" -> Bioreactor Design) must not head a list the question's own words found
    named = ent is not None and any("direct" in r["via"] for r in res.rows)
    lead = f"Lectures that cover {ent.label}:" if named else "Lectures that match your question:"
    return ToolOut(cards=cards, lead=lead, trace=res.trace,
                   tried=[f"{k}:{len(res.trace.get(k) or [])}" for k in ("direct", "lexical", "semantic", "graph")])


# rubric fields that are the teach-back grader's key, never shown to a student (answer-key isolation)
RUBRIC_HIDDEN = ("opening_question", "opening_variants", "transfer_questions", "gist_phrasings", "build_report")


def _rcfg(key: str, default: Any) -> Any:
    try:
        return config.get(f"reasoning.{key}")
    except Exception:  # noqa: BLE001
        return default


def _item_text(x: Any, *keys: str) -> Optional[str]:
    if isinstance(x, str):
        return x.strip() or None
    if isinstance(x, dict):
        for k in keys:
            v = x.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return None


def lecture_reasoning(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """For a why / how / explain question, the reviewed teaching notes of the best matching lectures: the core idea,
    up to three cause-and-effect links, common mistakes and definitions (CDF-inspired, selective). Adds to
    material_search's answer, so an empty result carries no message.

    Plans: MATERIAL (topic, skill, course, none).
    Reads: kb.nptel_lecture_rubric for the lecture cards material_search returned this turn (args prior_cards).
    Only rubrics with status auto_generated or reviewed; never the grader-only fields (opening and transfer questions,
    phrasings, probes, source quotes).
    Empty: (silent) when the model did not set ``explain`` (a why / how / explain question), or no lecture shown has a rubric.
    """
    if not args.get("explain"):
        return ToolOut(tried=["not_an_explain_question"])
    lec = [c for c in (args.get("prior_cards") or []) if getattr(c, "entity_type", None) == "lecture"]
    lec = lec[: int(_rcfg("lectures", 2))]
    if not lec:
        return ToolOut(tried=["no_lecture_cards"])
    keys = [c.entity_ref.split(":", 1)[1] for c in lec]
    pairs = [(k.split("#")[0], int(k.split("#")[1])) for k in keys if "#" in k]
    try:
        rows, _ = rt.reader.rows(
            "SELECT course_id, lecture_number, lecture_title, course_title, status, core_gist, core_points, "
            "causal_links, misconceptions, textbook_definitions, source_type, source_url, ingest_run_id, "
            "as_of_semester, generated_by FROM kb.nptel_lecture_rubric WHERE invalid_at IS NULL "
            "AND status IN ('auto_generated', 'reviewed') AND (course_id, lecture_number) IN "
            "(SELECT * FROM unnest(%s::text[], %s::int[]))", ([c for c, _ in pairs], [n for _, n in pairs]))
    except Exception as e:  # noqa: BLE001  rubric table not readable: the material answer stands alone
        try:
            rt.reader.conn().rollback()
        except Exception:  # noqa: BLE001
            pass
        return ToolOut(tried=[f"rubric_unavailable:{type(e).__name__}"])
    # lectures without a rubric row: the local generated notes (D113, Option A), read from a file into memory
    have = {f"{r['course_id']}#{r['lecture_number']}" for r in rows}
    try:
        from . import causal_notes
        local = causal_notes.load()
    except Exception:  # noqa: BLE001  a broken notes file must not cost the material answer
        local = {}
    rows += [local[k] for k in keys if k not in have and k in local]
    order = {k: i for i, k in enumerate(keys)}
    rows.sort(key=lambda r: order.get(f"{r['course_id']}#{r['lecture_number']}", 99))
    nl, nm, nd = int(_rcfg("causal_links", 3)), int(_rcfg("misconceptions", 2)), int(_rcfg("definitions", 2))
    cards = []
    for r in rows:
        mid = f"{r['course_id']}#{r['lecture_number']}"
        links = [t for t in (_item_text(x, "text") for x in (r.get("causal_links") or [])) if t][:nl]
        mis = [t for t in (_item_text(x, "text", "misconception", "wrong", "claim") for x in
                           (r.get("misconceptions") or [])) if t][:nm]
        defs = []
        for d in (r.get("textbook_definitions") or [])[:nd]:
            term, body = _item_text(d, "term", "name"), _item_text(d, "definition", "text")
            if term and body:
                defs.append(f"{term}: {body}")
        gist = (r.get("core_gist") or "").strip()
        if not (gist or links):
            continue
        course = title_case(r.get("course_title")) or r["course_id"]
        text = f"Teaching notes for lecture {r['lecture_number']} of {course}:" + (f" core idea: {gist}" if gist else "")
        if links:
            text += " Cause and effect: " + " | ".join(links)
        if mis:
            text += " Common mistakes: " + " | ".join(mis)
        if defs:
            text += " Definitions: " + " | ".join(defs)
        flags = ["inferred"] if r.get("status") != "reviewed" else []  # machine-built notes, not reviewed by a person
        cards.append(FactCard(
            fact_id=f"kb:rubric:{mid}", entity_ref=f"lecture:{mid}", entity_type="insight",
            fields={"lecture": r["lecture_number"], "course": course, "core_idea": gist or None,
                    "causal_links": len(links), "status": r.get("status")},
            text=text, source={**source_of(r, "lecture teaching notes"), "generated_by": r.get("generated_by")},
            flags=flags))
    return ToolOut(cards=cards, tried=[f"rubrics:{len(cards)}/{len(pairs)}"])


def skill_hours_tool(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """How many hours of lecture video build a skill: SUM(lecture length x coverage weight) / 3600 over the lectures
    mapped to it, with the courses that contribute most.

    Plans: SKILL_HOURS (skill, topic, goal), MATERIAL (skill).
    Reads: kb.v_lecture_skill_hours (migration 0035) through orchestrator/retrieval/skill_hours.py; a topic or goal
    counts the skills it teaches or needs. Deterministic, no model call. A lecture with no length uses its course's
    video_hours / total_lectures and is counted as estimated.
    Empty: NOT_IN_KB when no lecture is mapped to the skill (or the lecture-skill mapping is not built yet).
    """
    from . import skill_hours as sh
    assert ent is not None
    kind, eid = ent.entity_ref.split(":", 1)
    ids = [eid]
    if kind == "topic":
        rows, _ = rt.reader.rows("SELECT t->>'skill_id' AS s FROM kb.v_topic, jsonb_array_elements(coalesce(teaches, "
                                 "'[]'::jsonb)) t WHERE topic_id = %s", (eid,))
        ids = [r["s"] for r in rows if r.get("s")]
    elif kind == "goal":
        row = _goal_row(rt, eid)
        ids = [q["skill_id"] for q in (row or {}).get("requirements") or [] if q.get("skill_id")]
    elif kind != "skill":
        return ToolOut(empty_reason="OUT_OF_SCOPE")
    got = sh.hours_for(rt.reader, ids) if ids else {}
    if not got:
        built = sh.mapping_built(rt.reader)
        return ToolOut(empty_reason="NOT_IN_KB",
                       empty_text=(f"I have no lecture hours mapped to {ent.label} yet." if built else
                                   "I can't count lecture hours yet: the lecture-to-skill mapping isn't built."),
                       tried=["mapping_built" if built else "mapping_missing"])
    names = _skill_names(rt, list(got))
    cards = []
    for sid, h in sorted(got.items(), key=lambda kv: -kv[1].hours):
        label = names.get(sid) or h.label or sid
        top = ", ".join(f"{title_case(c['title']) or c['course_id']} ({num(round(c['hours'], 1))} h)"
                        for c in h.courses)
        est = f", {h.estimated_lectures} of them with an estimated length" if h.estimated_lectures else ""
        text = (f"{label}: about {num(round(h.hours, 1))} hours of lecture video across {h.lectures} lectures"
                f"{est}. Most from {top}.")
        cards.append(FactCard(
            fact_id=f"kb:skill_hours:{sid}", entity_ref=f"skill:{sid}", entity_type="skill",
            fields={"skill": label, "hours": round(h.hours, 2), "lectures": h.lectures,
                    "estimated_lectures": h.estimated_lectures, "courses": [c["course_id"] for c in h.courses]},
            text=text, source={"source_type": "derived", "label": "lecture lengths x lecture-skill coverage",
                               "mapping_sources": h.sources},
            flags=["inferred"] if set(h.sources) - {"admin"} else []))
    lead = None
    if len(cards) > 1:
        # each lecture once: a lecture that builds two of these skills is not two lectures of video
        total, n_lec = sh.union_hours(rt.reader, list(got))
        lead = (f"{ent.label}: about {num(round(total, 1))} hours of lecture video in all ({n_lec} lectures, each "
                f"counted once), by skill:")
    return ToolOut(cards=cards[:5], lead=lead)


def relation_path(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """How two things are related: the shortest chain of catalogue relations between them (prerequisite, builds a
    skill, teaches, needs, part of, a lecture covers), at most three steps, each step marked as stated in the data or
    inferred by matching.

    Plans: RELATION_PATH (course, skill, topic, goal).
    Reads: kb.v_course_card, kb.v_course_skill, kb.v_topic, kb.v_goal, kb.nptel_topic_link, kb.nptel_lecture_skill
    through orchestrator/retrieval/graph.py (bounded bidirectional search, cycle-safe; retrieval.graph).
    Empty: NO_MATCH when only one side resolved; NOT_IN_KB when no path exists within the bounds.
    """
    from . import graph
    target = args.get("target")
    if ent is None or target is None:
        return ToolOut(empty_reason="NO_MATCH", empty_text="I need both things you're asking about to trace a link.")
    res = graph.find_paths(rt.reader, ent.entity_ref, target.entity_ref)
    if not res.paths:
        why = res.trace.get("stopped") or "no path"
        return ToolOut(empty_reason="NOT_IN_KB", trace={"graph": res.trace},
                       empty_text=(f"I couldn't find a link between {ent.label} and {target.label} within "
                                   f"{res.trace['max_hops']} steps in my data."), tried=[f"graph:{why}"])
    cards = []
    for i, p in enumerate(res.paths):
        text = graph.render(p, ent.entity_ref, res.labels)
        inferred = any(not e.explicit for e in p)
        cards.append(FactCard(
            fact_id=f"kb:path:{ent.entity_ref}:{target.entity_ref}:{i}", entity_ref=target.entity_ref,
            entity_type="insight",
            fields={"from": ent.label, "to": target.label, "steps": len(p),
                    "relations": [f"{e.a} {e.kind} {e.b}" for e in p],
                    "explicit": [e.explicit for e in p]},
            text=f"{ent.label} -> {target.label} in {len(p)} step(s): {text}",
            source={"source_type": "derived", "label": "catalogue relations",
                    "tables": sorted({e.source for e in p})},
            flags=["inferred"] if inferred else []))
    lead = f"How {ent.label} connects to {target.label}:"
    return ToolOut(cards=cards, lead=lead, trace={"graph": res.trace},
                   tried=[f"graph:{len(res.paths)} path(s), {res.trace.get('visited')} nodes"])


def practice_for(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Up to three practice items for a topic or skill, easiest first. Adds to another tool's answer, so an empty
    result carries no message.

    Plans: WHERE_TAUGHT (topic), RESOURCES (topic).
    Reads: kb.v_practice_item by topic_ids or skills_evaluated, else the items kb.concept_link ties to it (D92).
    """
    assert ent is not None
    ids = _members(ent) + [ent.entity_ref.split(":", 1)[1]]
    rows, _ = rt.reader.rows("SELECT item_id, title, type, difficulty FROM kb.v_practice_item "
                             "WHERE topic_ids ?| %s OR skills_evaluated ?| %s ORDER BY difficulty, title",
                             (ids, ids), cap=10)
    if not rows:  # the practice items the crosswalk ties to it by name or through its topics (D92)
        pids = linked_ids(rt, ent.entity_ref, "practice", 10)
        if pids:
            rows, _ = rt.reader.rows("SELECT item_id, title, type, difficulty FROM kb.v_practice_item "
                                     "WHERE item_id = ANY(%s) ORDER BY difficulty, title", (pids,), cap=10)
    if not rows:
        return ToolOut()
    cards = [FactCard(fact_id=f"kb:practice:{r['item_id']}", entity_ref=f"practice:{r['item_id']}",
                      entity_type="practice", fields={"title": r["title"]},
                      text=f"Practice: {r['title']}.", source={"label": "practice bank"}) for r in rows[:3]]
    return ToolOut(cards=cards)


# ---------------------------------------------------------------- placement tracks
def role_track_card(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """A placement track: its family, key skills, usual selection rounds, and up to two pieces of placement-cell
    advice.

    Plans: DESCRIBE, REQUIRES, GAP, ROLE_INFO, RESOURCES and COMPARE (role_track); also called by ``career_gap``.
    Reads: kb.v_role_track, kb.v_track_insight.
    Empty: NOT_IN_KB.
    It names skills, not courses; REQUIRES and COMPARE also run ``courses_for_track`` for the courses (D92).
    """
    assert ent is not None
    tid = ent.entity_ref.split(":", 1)[1]
    rows, _ = rt.reader.rows("SELECT * FROM kb.v_role_track WHERE track_id = %s", (tid,))
    if not rows:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have the {ent.label} track in my data.")
    r = rows[0]
    core = [s["label"] or s["tag"] for s in r["skills"] if (s.get("emphasis") or "") in ("core", "high", "primary")]
    skills = core or [s["label"] or s["tag"] for s in r["skills"]][:4]
    rounds = [str(x).replace("_", " ") for x in (r["rounds"] or [])][:4]
    s = f"{r['track_name']} ({r['family_name'] or r['family_id']}): key skills {join_or(skills[:4], 'and')}"
    if rounds:
        s += f"; selection usually includes {join_or(rounds, 'and')}"
    s += "."
    cards = [FactCard(fact_id=f"kb:track:{tid}", entity_ref=ent.entity_ref, entity_type="role_track",
                      fields={"track": r["track_name"], "skills": join_or(skills[:4], "and"),
                              "rounds": join_or(rounds, "and")},
                      text=s, source=source_of(r, "placement cell"))]
    ins, _ = rt.reader.rows("SELECT insight_id, text, claim_strength FROM kb.v_track_insight WHERE track_id = %s "
                            "AND kind = 'prep_advice' ORDER BY insight_id", (tid,), cap=2)
    for i in ins:
        lead = "The placement cell suggests: " if i["claim_strength"] != "synthesised_advice" else "Prep advice: "
        cards.append(FactCard(fact_id=f"kb:insight:{i['insight_id']}", entity_ref=ent.entity_ref,
                              entity_type="insight", fields={"quote": i["text"]}, text=lead + i["text"],
                              source={"label": "placement cell", "claim_strength": i["claim_strength"]}))
    return ToolOut(cards=cards)


def courses_for_track(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Courses that build a placement track's skills, for "which courses / electives help for <track>": up to five,
    the student's own plan first, then by link strength. Adds to ``role_track_card``, which names skills, not courses.

    Plans: REQUIRES (role_track), COMPARE (role_track).
    Reads: kb.concept_link (track -> skill, the same skill in other vocabularies, then skill -> course; D92),
    kb.v_course_card.
    Empty: silent (no card) when no track skill links to a course.
    """
    assert ent is not None
    skills = linked(rt, ent.entity_ref, "skill", 8)
    # one more hop: a placement skill often has no course map, but the same skill in another vocabulary does
    hop = {s["dst_ref"]: float(s["score"]) for s in skills}
    for s in list(skills):
        for s2 in linked(rt, s["dst_ref"], "skill", 5):
            sc = float(s["score"]) * float(s2["score"])
            if sc > hop.get(s2["dst_ref"], 0):
                hop[s2["dst_ref"]] = sc
    skills = [{"dst_ref": k, "score": v} for k, v in hop.items()]
    score: dict[str, float] = {}
    via: dict[str, str] = {}
    for sk in skills:
        for c in linked(rt, sk["dst_ref"], "course", 10):
            code = c["dst_ref"].split(":", 1)[1]
            sc = float(sk["score"]) * float(c["score"])
            if sc > score.get(code, 0):
                score[code], via[code] = sc, sk["dst_ref"]
    if not score:
        return ToolOut(tried=["crosswalk"])
    rows, _ = rt.reader.rows("SELECT code, title, dept, in_engine_kb, source_type, source_url, ingest_run_id, "
                             "as_of_semester FROM kb.v_course_card WHERE code = ANY(%s)", (list(score),), cap=60)
    names = _labels(rt, list(set(via.values())))
    ctx = rt.ctx
    # the track's field decides, not the student's department: a software track should not lead with CHE courses
    rows.sort(key=lambda r: (r["code"] not in ctx.plan_terms and r["code"] not in ctx.current, -round(score[r["code"]], 2),
                             not r["in_engine_kb"], r["code"]))
    cards = []
    for r in rows[:5]:
        sk = names.get(via[r["code"]], "")
        cards.append(FactCard(fact_id=f"kb:track_course:{ent.entity_ref.split(':', 1)[1]}:{r['code']}",
                              entity_ref=f"course:{r['code']}", entity_type="course",
                              fields={"code": r["code"], "title": title_case(r["title"]), "skill": sk},
                              text=f"{r['code']} {title_case(r['title'])} builds {sk}.",
                              source=source_of(r, "course skill map")))
    return ToolOut(cards=cards, lead=f"Courses that build the {ent.label} skills:", tried=["crosswalk"])


def _labels(rt: Runtime, refs: list[str]) -> dict[str, str]:
    if not refs:
        return {}
    rows, _ = rt.reader.rows("SELECT entity_ref, label FROM kb.entity_search WHERE entity_ref = ANY(%s)", (refs,))
    return {r["entity_ref"]: r["label"] for r in rows}


def goal_fit(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """How a course serves the student's active goals: which of each goal's required skills it builds. Lets a
    comparison say which option fits the goal instead of listing two course cards (review 2).

    Plans: COMPARE (course).
    Reads: kb.v_goal requirements for ``ctx.goal_refs``, kb.v_course_skill, kb.v_skill (names, so a skill counted
    under another list's id still matches).
    Empty: silent when the student has no active goal; a card saying "none" when the course builds none of them.
    """
    assert ent is not None
    if not rt.ctx.goal_refs:
        return ToolOut()
    code = ent.entity_ref.split(":", 1)[1]
    built, _ = rt.reader.rows("SELECT DISTINCT skill_id, skill_name FROM kb.v_course_skill WHERE course_code = %s",
                              (code,), cap=100)

    def norm(s: str) -> str:  # "Data Structures & Algorithms" == "Data structures and algorithms"
        return " ".join(re.findall(r"[a-z0-9]+", s.lower().replace("&", " and ")))
    have = {norm(r["skill_name"]) for r in built}
    have_ids = {r["skill_id"] for r in built}
    cards = []
    for gid in rt.ctx.goal_refs[:3]:
        g = _goal_row(rt, gid)
        if not g or not g.get("requirements"):
            continue
        names = _skill_names(rt, [r["skill_id"] for r in g["requirements"]])

        def builds(sid: str) -> bool:
            # name match, then the same skill under another list's id through the crosswalk (D92). Exact
            # lower-case names said ESO207 built no DSA and CS201 "none of the required skills" (sim 3 Q11)
            if sid in have_ids or norm(names.get(sid, sid)) in have:
                return True
            return bool(set(linked_ids(rt, f"skill:{sid}", "skill", 20)) & have_ids)
        hit = sorted({names.get(r["skill_id"], r["skill_id"]) for r in g["requirements"] if builds(r["skill_id"])})
        own = sorted({r["skill_name"] for r in built})[:3]
        s = (f"For your goal {g['name']}, {code} builds {join_or(hit, 'and')}." if hit
             else f"For your goal {g['name']}, {code} doesn't directly build any of its skills"
                  + (f" (it builds {join_or(own, 'and')})." if own else "."))
        cards.append(FactCard(fact_id=f"kb:goal_fit:{code}:{gid}", entity_ref=ent.entity_ref, entity_type="course",
                              fields={"code": code, "goal": g["name"], "skills": join_or(hit, "and") if hit else "none",
                                      "n": str(len(hit))},
                              text=s, source=source_of(g, "goal profiles")))
    return ToolOut(cards=cards)

def courses_for_career(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Courses that help toward a career, for "which courses help for data science roles": through the career's
    closest placement track (``courses_for_track``) or plannable goal (the courses that build the most of its required
    skills). "data science roles" resolved to a career, whose card names no course (review 3 Q12).

    Plans: REQUIRES (career).
    Reads: ``career_bridge`` (goal or track by name), kb.v_goal requirements, kb.v_course_skill, kb.v_course_card.
    Empty: silent when the career has no goal or track, or they reach no course.
    """
    assert ent is not None
    rows, _ = rt.reader.rows("SELECT * FROM kb.v_career WHERE career_id = %s", (ent.entity_ref.split(":", 1)[1],))
    br = career_bridge(rt, rows[0]) if rows else None
    if not br:
        return ToolOut()
    rel = Candidate(entity_ref=br["related_ref"], entity_type=br["related_type"], label=br["related_label"],
                    score=1.0, method="reference")
    if rel.entity_type == "role_track":
        out = courses_for_track(rt, rel, args)
        if out.cards:
            out.lead = f"Courses that help toward {ent.label} (via the {rel.label} track):"
        return out
    g = _goal_row(rt, rel.entity_ref.split(":", 1)[1])
    ids = [r["skill_id"] for r in (g or {}).get("requirements") or []]
    if not ids:
        return ToolOut()
    names = _skill_names(rt, ids)
    hits, _ = rt.reader.rows(
        "SELECT s.course_code AS code, c.title, count(DISTINCT lower(s.skill_name)) AS n, "
        "string_agg(DISTINCT s.skill_name, ', ') AS skills FROM kb.v_course_skill s JOIN kb.v_course_card c "
        "ON c.code = s.course_code WHERE lower(s.skill_name) = ANY(%s) GROUP BY s.course_code, c.title "
        "ORDER BY count(DISTINCT lower(s.skill_name)) DESC, s.course_code LIMIT 5",
        ([n.lower() for n in names.values()],), cap=5)
    for h in hits:  # one spelling per skill ("Programming fundamentals" and "Programming Fundamentals")
        h["skills"] = join_or(list({x.strip().lower(): x.strip() for x in h["skills"].split(",")}.values()), "and")
    cards = [FactCard(fact_id=f"kb:career_course:{ent.entity_ref.split(':', 1)[1]}:{h['code']}",
                      entity_ref=f"course:{h['code']}", entity_type="course",
                      fields={"code": h["code"], "title": title_case(h["title"]), "skills": h["skills"]},
                      text=f"{h['code']} {title_case(h['title'])} builds {h['skills']}.",
                      source={"label": "course skill map"}) for h in hits]
    return ToolOut(cards=cards, lead=f"Courses that help toward {ent.label} (via the {g['name']} goal):" if cards
                   else None)

# ---------------------------------------------------------------- dated things
def opportunities(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Dated opportunities (hackathons, competitions, internships, talks), optionally narrowed by ``kind`` (a soft
    filter). Ladder (D91): ``resolved`` (the opportunity the student named, whatever its date), then the window the
    question sets ("this sem", "this month": ``opportunities.scope_days``; else ``window_days``), then a widened
    window (``widen_days``), whose lead says the next ones are later.

    Plans: DEADLINE (opportunity); also part of ``deadlines``.
    Reads: kb.v_opportunity.
    Empty: NOT_IN_KB after all three rungs. Review 2 Q12 resolved the February hackathon and then dropped it with
    a fixed 30-day window; the ``resolved`` rung keeps it.
    """
    start = rt.now.date()
    q = str(args.get("question") or "")
    scope = re.search(r"\b(?:this|next|coming|the)\s+(week|month|sem|semester|term|year)\b", q, re.I)
    days = int(config.get("opportunities.scope_days")[scope.group(1).lower()]) if scope else \
        int(args.get("window_days") or 30)
    kind = args.get("kind")

    def fetch(until_days: int) -> list[dict[str, Any]]:
        rows, _ = rt.reader.rows("SELECT * FROM kb.v_opportunity WHERE \"date\" >= %s AND \"date\" <= %s "
                                 "ORDER BY \"date\", title", (start, start + timedelta(days=until_days)), cap=20)
        if kind:  # a soft filter: no row of that kind keeps them all
            rows = [r for r in rows if kind in (r["kind"] or "").lower() or kind in r["title"].lower()] or rows
        return rows

    def resolved() -> list[dict[str, Any]]:  # the opportunity the student named, whatever its date (Q12)
        if ent is None or ent.entity_type != "opportunity":
            return []
        rows, _ = rt.reader.rows("SELECT * FROM kb.v_opportunity WHERE opportunity_id = %s AND \"date\" >= %s",
                                 (ent.entity_ref.split(":", 1)[1], start))
        return rows

    widen = int(config.get("opportunities.widen_days"))
    rows, tried = ladder([("resolved", resolved), (f"window_{days}d", lambda: fetch(days)),
                          (f"widened_{widen}d", lambda: fetch(max(widen, days)))])
    if not rows:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have any opportunities in the next {days} days.",
                       tried=tried)
    cards = []
    for r in rows[:5]:
        d: date = r["date"]
        s = f"{r['title']} ({str(r['kind']).replace('_', ' ')}), {d:%a %d %b}."
        cards.append(FactCard(fact_id=f"kb:opp:{r['opportunity_id']}", entity_ref=f"opportunity:{r['opportunity_id']}",
                              entity_type="opportunity", fields={"title": r["title"], "date": f"{d:%a %d %b}"},
                              text=s, source=source_of(r, "opportunities")))
    lead = (f"Nothing in the next {days} days; the next ones:" if tried[-1].startswith("widened")
            else f"Coming up in the next {days} days:" if tried[-1].startswith("window") else None)
    return ToolOut(cards=cards, lead=lead, tried=tried)


_EXAM_WORD = re.compile(r"\b(gate|cat|gre|gmat|upsc|toefl|ielts|jee|exam)\b", re.I)


def exam_timeline(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Competitive exam dates from kb.competitive_exam (D35), each with its source; never a date without one.

    Plans: none directly; ``deadlines`` calls it for an exam goal.
    Empty: NOT_INGESTED_YET, pointing to the exam's official website.
    """
    name = ent.label if ent else "that exam"
    words = {w.lower() for w in _EXAM_WORD.findall(name)} - {"exam"}
    rows, _ = rt.reader.rows(
        "SELECT exam_id, name, exam_date, registration_open, registration_close, source_url, source_type "
        "FROM kb.competitive_exam WHERE invalid_at IS NULL AND exam_date IS NOT NULL ORDER BY exam_date", cap=50)
    hits = [r for r in rows if r["source_url"] and (not words or words & set(re.findall(r"[a-z]+", r["name"].lower())))]
    if not hits:
        return ToolOut(empty_reason="NOT_INGESTED_YET",
                       empty_text=f"I don't have confirmed dates for {name} yet. The exam's official website "
                                  f"announces them; I can remind you to check.")
    cards = []
    for r in hits[:3]:
        d = r["exam_date"].astimezone(rt.now.tzinfo) if rt.now.tzinfo else r["exam_date"]
        s = f"{r['name']} is on {d:%a %d %b %Y}"
        if r["registration_open"] and r["registration_close"]:
            s += f"; registration runs {r['registration_open']:%d %b} to {r['registration_close']:%d %b %Y}"
        s += f" (source: {r['source_url']}). I can add it to your calendar if you plan to take it."
        cards.append(FactCard(fact_id=f"kb:exam:{r['exam_id']}", entity_ref=f"exam:{r['exam_id']}",
                              entity_type="exam", fields={"exam": r["name"], "date": f"{d:%a %d %b %Y}"}, text=s,
                              source={"label": "exam notice", "source_type": r["source_type"],
                                      "source_url": r["source_url"]}))
    return ToolOut(cards=cards)


def _academic_dates(rt: Runtime, days: int) -> list[FactCard]:
    """Upcoming academic-calendar events (kb.academic_event, D35) for an undergraduate, within ``days``."""
    start = rt.now.date()
    rows, _ = rt.reader.rows(
        "SELECT event_id, activity, kind, start_date, end_date FROM kb.academic_event WHERE invalid_at IS NULL "
        "AND (audience IS NULL OR audience = 'Students') AND end_date >= %s AND start_date <= %s "
        "ORDER BY start_date, ord", (start, start + timedelta(days=days)), cap=10)
    cards = []
    for r in rows[:5]:
        when = f"{r['start_date']:%a %d %b}" + (f" to {r['end_date']:%a %d %b}" if r["end_date"] != r["start_date"]
                                                 else "")
        cards.append(FactCard(fact_id=f"kb:acad:{r['event_id']}", entity_ref=f"academic_event:{r['event_id']}",
                              entity_type="academic_event", fields={"activity": r["activity"], "date": when},
                              text=f"{r['activity']}, {when}.", source={"label": "academic calendar",
                                                                        "source_type": "institute"}))
    return cards


def deadlines(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """What is coming up: academic-calendar dates (for an undergraduate) and opportunities in the window; for an
    exam goal (GATE, CAT, ...) the exam's own dates (``exam_timeline``).

    Plans: DEADLINE (goal, none).
    Reads: kb.academic_event, kb.v_opportunity, kb.competitive_exam.
    Empty: NOT_IN_KB with "nothing on the academic calendar in that window either".
    Known gaps (tool review 2026-12-02): it reads institute dates, not the student's calendar, so it can disagree
    with the week-load view (Q12 vs Q17: mid-sem window here, no exams in the calendar view).
    """
    if ent is not None and ent.entity_type == "goal" and _EXAM_WORD.search(ent.label):
        return exam_timeline(rt, ent, args)
    out = opportunities(rt, None, args)
    acad = _academic_dates(rt, int(args.get("window_days") or 30))
    if acad:
        out.cards = acad + list(out.cards)
        out.empty_reason, out.empty_text = None, None
    elif not out.cards:
        out.empty_text = (out.empty_text or "") + " Nothing on the academic calendar in that window either."
    return out


# ---------------------------------------------------------------- careers (RC, R-D6)
SIGNAL_VERB = re.compile(r"(?<=\s)(?:[A-Z][a-z]+(?:-[a-z]+)?(?:s|ed)|Built|Wrote|Rewrote|Ran|Made|Read|Led|Took|Kept|Set|Taught|Found|Sold|Drew|Gave|Held|Met|Won|Brought|Bought|Chose|Sent|Spoke|Thought|Saw|Did|Went|Began|"
                         r"Became|Broke|Spent|Paid|Left|Put|Cut|Grew)(?=[\s,])")


def _career_reason(why: str, kind: Optional[str]) -> str:
    """Why a career matched, in words that fit the signal's kind. An interest row is "<interest> Enjoys <activity>";
    quoting 80 raw characters cut words in half ("efficient algo", review 3 Q13). Ambition rows ("Want to become an
    ML engineer ...") and responsibility rows ("Coached beginners ...") read "it fits your interest in Want to
    become ..." under the interest wording (D117), so each kind has its own."""
    if not why:
        return ""
    if kind == "ambition" or re.match(r"(?i)want to\b", why):
        rest = re.sub(r"(?i)^want to\s+", "", why)
        return f"it fits wanting to {short_words(rest, 70)}"
    # interest and responsibility rows are "<label> <Activity>", the activity starting at a capitalised verb ("Chess
    # Enjoys ...", "Fest head or overall coordinator Sets the fest goals ...", "... work Negotiated a ...")
    m = SIGNAL_VERB.search(why)
    label, act = (why[:m.start()].strip(), why[m.start():].strip()) if m else (why, "")
    act = act[:1].lower() + act[1:]
    if kind == "por":
        return f"it builds on experience in {short_words(label[:1].lower() + label[1:], 60)}" + (
            f" ({short_words(act, 70)})" if act else "")
    return f"it fits an interest in {short_words(label, 60)}" + (f" ({short_words(act, 70)})" if act else "")


def career_suggest(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Careers worth exploring from the student's interests (hobbies, roles, subjects they like): up to five, each
    with the signal that matched.

    Plans: EXPLORE (no entity). ``args['interests']`` are the student's words.
    Reads: the career exploration map through ``backend.app.ingest.careers.search``; by embedding when an embedder
    is configured, else a word match labelled "a rough match".
    Empty: NO_MATCH, asking what the student enjoys.
    """
    from backend.app.ingest import careers as CE

    interests = [t for t in (args.get("interests") or []) if t and t.strip()]
    if not interests:
        return ToolOut(empty_reason="NO_MATCH", empty_text="What do you enjoy doing, in or outside class? Tell me "
                                                           "and I'll suggest careers worth exploring.")
    res = CE.search(rt.reader, "; ".join(interests), embedder=rt.embedder, model=rt.model)  # type: ignore[arg-type]
    if not res["careers"]:
        return ToolOut(empty_reason="NO_MATCH", empty_text="I couldn't match that to any career in my data. "
                                                           "Tell me a bit more about what you enjoy.")
    rough = res["method"] != "embedding"
    cards = []
    for c in res["careers"][:5]:
        why = c["why"][0]["text"] if c["why"] else ""
        reason = _career_reason(why, c["why"][0].get("kind") if c["why"] else None)
        s = f"{c['name']}" + (f": {reason}" if reason else "")
        s += "" if s.endswith("...") else "."  # "learning...." read as a typo
        cards.append(FactCard(fact_id=f"kb:career_fit:{c['career_id']}", entity_ref=f"career:{c['career_id']}",
                              entity_type="career", fields={"career": c["name"], "why": why[:80]},
                              text=s, rank_score=c["score"], source={"label": "career exploration map",
                                                                     "method": res["method"]},
                              flags=["rough_match"] if rough else []))
    return ToolOut(cards=cards, lead=("Careers worth exploring (a rough match on your words):" if rough else
                                      "Careers worth exploring, from what you told me:"),
                   flags=["rough_match"] if rough else [])


def career_card(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """One career: what a typical day looks like, and the closest goal or placement track the planner can work
    towards (``career_bridge``), or that it cannot be planned yet.

    Plans: DESCRIBE, REQUIRES, CAREER_INFO and COMPARE (career).
    Reads: kb.v_career.
    Empty: NOT_IN_KB.
    """
    assert ent is not None
    cid = ent.entity_ref.split(":", 1)[1]
    rows, _ = rt.reader.rows("SELECT * FROM kb.v_career WHERE career_id = %s", (cid,))
    if not rows:
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=f"I don't have {ent.label} in my data.")
    r = rows[0]
    desc = (r["description"] or "").strip()
    s = f"{r['name']}: a typical day: {desc[:220]}" if desc else f"{r['name']}."
    fields: dict[str, Any] = {"career": r["name"]}
    bridge = career_bridge(rt, r)
    if bridge:
        fields.update(bridge)
        s += (f" The closest goal I can plan for is {bridge['related_label']}." if bridge["related_type"] == "goal"
              else f" The closest placement track is {bridge['related_label']}.")
    else:
        s += " I can't plan towards this career yet."
    return ToolOut(cards=[FactCard(fact_id=f"kb:career:{cid}", entity_ref=ent.entity_ref, entity_type="career",
                                   fields=fields, text=s, source=source_of(r, "career exploration map"),
                                   flags=[] if bridge else ["not_plannable"])])


def career_bridge(rt: Runtime, row: dict[str, Any]) -> Optional[dict[str, Any]]:
    """R-Q1 = B: a name match at query time to a goal or a placement track, used only when RESOLVED."""
    if rt.resolve is None:
        return None
    for text in [row["base_role"], row["name"]]:
        if not text:
            continue
        res = rt.resolve(text, ["goal", "role_track"], type_priority=["goal", "role_track"])
        if res.decision == "RESOLVED":
            e = res.candidates[0]
            return {"related_ref": e.entity_ref, "related_label": e.label, "related_type": e.entity_type}
    return None


def career_gap(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """A career card plus the gap to its closest plannable goal (``gap_for_goal``) or placement track.

    Plans: GAP (career), PATH (career).
    Reads: as ``career_card``, then ``gap_for_goal`` or ``role_track_card``.
    Empty: as ``career_card``.
    """
    out = career_card(rt, ent, args)
    if not out.cards:
        return out
    f = out.cards[0].fields
    if f.get("related_type") == "goal":
        g = Candidate(entity_ref=f["related_ref"], entity_type="goal", label=f["related_label"], score=1.0,
                      method="reference")
        gap = gap_for_goal(rt, g, args)
        out.cards += gap.cards
    elif f.get("related_type") == "role_track":
        t = Candidate(entity_ref=f["related_ref"], entity_type="role_track", label=f["related_label"], score=1.0,
                      method="reference")
        out.cards += role_track_card(rt, t, args).cards[:1]
    return out


def faculty_search(rt: Runtime, ent: Optional[Candidate], args: dict[str, Any]) -> ToolOut:
    """Anonymized faculty profiles and research areas by topic or department from the research map.

    Plans: FACULTY (no entity). The model passes ``args['topic']`` (research keywords) and ``args['department']``.
    Reads: kb.v_faculty, kb.faculty_interest, kb.faculty_embedding, kb.academic_unit.
    Empty: NOT_INGESTED_YET when faculty tables are absent; NOT_IN_KB when nothing matches.
    """
    from .faculty import search_faculty

    res = search_faculty(rt.reader, str(args.get("topic") or ""), dept=args.get("department"),
                         embedder=rt.embedder, model=rt.model)
    status = res.get("status")
    if status == "not_ingested":
        return ToolOut(empty_reason="NOT_INGESTED_YET", empty_text=res["message"])
    if status == "empty":
        return ToolOut(empty_reason="NOT_IN_KB", empty_text=res.get("message") or "No matching faculty found.")

    cards: list[FactCard] = []
    mode = res.get("mode")
    if mode == "department_summary":
        dept = res.get("dept") or ""
        dname = res.get("dept_name") or dept
        topics = [t["label"] for t in (res.get("top_interests") or [])[:8]]
        total = res.get("total_in_dept") or len(res.get("faculty") or [])
        s = (f"{dname} ({dept}) has {total} faculty members in the research map"
             + (f" (top research areas: {', '.join(topics)})" if topics else "")
             + "; names are anonymized (prof_XXXX).")
        cards.append(FactCard(
            fact_id=f"kb:faculty_unit:{dept}",
            entity_ref=f"faculty_unit:{dept}",
            entity_type="faculty",
            fields={"dept": dept, "dept_name": dname, "faculty_count": total, "top_interests": topics,
                    "names_anonymized": True},
            text=s,
            source={"label": "faculty research map", "source_type": "institute"},
        ))
    elif mode == "overview":
        themes = [f"{t['theme']} ({t['faculty_count']})" for t in (res.get("themes") or [])[:6]]
        topics = [t["label"] for t in (res.get("top_interests") or [])[:8]]
        s = ("Faculty research areas cover "
             + (", ".join(themes) if themes else "multiple departments")
             + (f"; common topics include {', '.join(topics)}" if topics else "")
             + " (names are anonymized as prof_XXXX; filter by department or topic to list matching faculty).")
        cards.append(FactCard(
            fact_id="kb:faculty_overview",
            entity_ref="faculty:overview",
            entity_type="faculty",
            fields={"themes": themes, "top_interests": topics, "names_anonymized": True},
            text=s,
            source={"label": "faculty research map", "source_type": "institute"},
        ))

    for f in (res.get("faculty") or [])[:6]:
        topics = list(f.get("research_topics") or [])[:5]
        matched = list(f.get("matched_interests") or [])[:4]
        shown_topics = matched or topics
        unit = f.get("unit_code") or ""
        title = f.get("title") or "Faculty"
        name = f.get("name") or f.get("faculty_id")
        s = f"{name} ({title}, {unit})" + (f" researches {', '.join(shown_topics)}." if shown_topics else ".")
        cards.append(FactCard(
            fact_id=f"kb:faculty:{f['faculty_id']}",
            entity_ref=f"faculty:{f['faculty_id']}",
            entity_type="faculty",
            fields={"faculty_id": f["faculty_id"], "name": name, "unit_code": unit, "title": title,
                    "research_topics": topics, "contact_guidance": f.get("contact_guidance"),
                    "names_anonymized": True},
            text=s,
            source=source_of(f, "faculty research map"),
        ))

    lead = None
    if res.get("faculty") and mode != "id_lookup":
        tq = res.get("topic_query")
        dept = res.get("dept")
        where = f" in {dept}" if dept else ""
        what = f" matching {tq}" if tq else ""
        lead = f"Faculty in the research map{where}{what} (names anonymized as prof_XXXX):"
    return ToolOut(cards=cards, lead=lead)


# ---------------------------------------------------------------- registry
TOOLS: dict[str, Callable[[Runtime, Optional[Candidate], dict[str, Any]], ToolOut]] = {
    "course_card": course_card, "offerings": offerings, "prereq_check": prereq_check, "skills_taught": skills_taught,
    "courses_for_skill": courses_for_skill, "where_taught": where_taught, "goal_requirements": goal_requirements,
    "gap_for_goal": gap_for_goal, "goal_path": goal_path, "template_status": template_status,
    "rule_lookup": rule_lookup, "mastery_for_skill": mastery_for_skill, "resources_for": resources_for,
    "practice_for": practice_for, "role_track_card": role_track_card, "opportunities": opportunities,
    "deadlines": deadlines, "exam_timeline": exam_timeline, "career_suggest": career_suggest,
    "career_card": career_card, "career_gap": career_gap, "programme_total": programme_total,
    "courses_for_track": courses_for_track, "goal_fit": goal_fit, "courses_for_career": courses_for_career,
    "course_topics": course_topics, "topic_courses": topic_courses, "material_search": material_search,
    "lecture_reasoning": lecture_reasoning, "skill_hours": skill_hours_tool, "relation_path": relation_path,
    "faculty_search": faculty_search,
}


def tool_purpose(name: str) -> str:
    """The first sentence block of a tool's docstring: what it answers. The audit's tool_calls carry it, so a
    reviewer reading a turn sees why a tool ran, and plan loading refuses a tool without one."""
    doc = (TOOLS[name].__doc__ or "").strip()
    return " ".join(doc.split("\n\n", 1)[0].split()) if doc else ""


def tool_plans(name: str) -> set[str]:
    """The ask_types a tool's docstring says it serves ("Plans: WHEN (course), ..."), for the plan-table check."""
    m = re.search(r"Plans:(.*?)(?:\n\s*\n|\n\s*[A-Z][a-z]+:|$)", TOOLS[name].__doc__ or "", re.S)
    return set(re.findall(r"\b([A-Z][A-Z_]{2,})\b", m.group(1))) if m else set()
