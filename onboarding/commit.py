"""Commit: write the onboarded student into the shared record through the recommender's store interface
(``PgStore.save_profile`` / ``save_goals`` / ``save_preferences`` / ``save_mastery``), never through its tables.

Idempotent: committing the same session state twice writes nothing new (the store compares documents) and emits no
second event (event keys include a hash of the payload)."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from typing import Any, Optional

from recommendation_system.src.models import (Backlog, CompletedCourse, GoalInstance, Goals, Mastery, Preferences,
                                              Profile, SkillMastery, StreamWeight, effective_course_type,
                                              template_semester_for)

from .store import OnboardingStore


class CommitError(ValueError):
    pass


def _h(x: Any) -> str:
    return hashlib.sha1(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:12]


def allocate_student_id(store: OnboardingStore) -> str:
    """Next free synthetic id S5000+ (seed personas use lower numbers). Taken under an advisory lock."""
    c = store.conn()
    with c.transaction():
        c.execute("SELECT pg_advisory_xact_lock(hashtext('onboarding.student_id'))")
        rows = c.execute("SELECT student_id FROM student.student UNION SELECT student_id FROM onboarding.session "
                         "WHERE student_id IS NOT NULL").fetchall()
        nums = [int(r["student_id"][1:]) for r in rows if re.fullmatch(r"S\d{4,}", r["student_id"] or "")]
        return f"S{max([4999] + nums) + 1:04d}"


def _target_date(window: Optional[str], now: datetime, years_left: Optional[int]) -> Optional[date]:
    d = now.date()
    if window == "this_term":
        return d + timedelta(weeks=12)
    if window == "one_year":
        return d + timedelta(days=365)
    if window == "two_years":
        return d + timedelta(days=730)
    if window == "graduation" and years_left is not None:
        return date(d.year + max(years_left, 0) + (1 if d.month >= 7 else 0), 5, 31)
    return None


def remaining_slots(kb: Any, programme_id: str, completed: list[CompletedCourse]) -> tuple[dict[str, int], list[str]]:
    """Credits still needed per slot type: the programme's slot credits minus the credits of completed courses the
    engine KB knows, by course type (the rule the recommender itself applies at the end of a term, service.py). A
    completed course the engine KB lacks cannot be placed in a slot: it is reported, not guessed."""
    if kb is None:
        return {}, ["remaining slot credits not computed: no engine KB"]
    prog = kb.structure.programme_for(programme_id)  # the student's programme among all loaded ones (D48)
    if prog.id != programme_id:
        return {}, [f"remaining slot credits not computed: the engine KB is for {prog.id}, not {programme_id}"]
    need: dict[str, int] = {}
    for sl in prog.slots:
        need[sl.type] = need.get(sl.type, 0) + int(sl.credits)
    courses = {c.code: c for c in kb.structure.courses}
    unplaced = []
    for c in completed:
        k = courses.get(c.code)
        ty = effective_course_type(k, programme_id) if k is not None else None  # branch-relative slot (D48)
        if k is None or ty not in need:
            unplaced.append(c.code)
            continue
        need[ty] = max(0, need[ty] - int(k.credits))
    notes = []
    if unplaced:
        notes.append("completed courses not in the engine KB, so not counted against a slot (credits may be "
                     "over-planned until they are added): " + ", ".join(sorted(unplaced)))
    if not completed:
        notes.append("no completed courses given: remaining slot credits assume none of the programme is done")
    return need, notes


def _base(code: str) -> str:
    # a typed or catalogue code may carry a suffix (MTH101A) the engine KB's code lacks, or the reverse
    return code[:-1] if code and code[-1].isalpha() and code[-2:-1].isdigit() else (code or "")


def _assume_template(kb: Any, prof: dict[str, Any], have: set[str], basket_picks: dict[str, Any],
                     typed_current: bool) -> tuple[list[CompletedCourse], list[str], list[str], dict[str, int]]:
    """No gradesheet for a student past semester 1 (no ledger, or a typed one that may be partial): the template's
    compulsory courses of the earlier semesters that the student did not list are assumed passed, and the current
    semester's are taken as registered unless they typed their own, all self-declared (PS 2.2). The elective
    baskets of those semesters come from the basket answers: a named course counts as completed; "not sure" counts
    the slot's usual credits as done, so the planner does not schedule that elective a second time. Without this
    the planner has to fit the whole programme into the terms left, the hard credit rules fail and no plan is
    committed. A gradesheet later replaces the assumption.

    Returns (completed, current, notes, slot credits done without a course)."""
    if kb is None or kb.structure.programme_for(prof.get("programme_id")).id != prof.get("programme_id"):
        return [], [], [], {}
    try:
        year, kind = int(prof["current_year"]), str(prof["current_term"]).split("-")[1]
    except (KeyError, ValueError, IndexError):
        return [], [], [], {}
    sem_now = 2 * (year - 1) + (2 if kind == "EVEN" else 1)
    if sem_now <= 1:
        return [], [], [], {}
    have_base = {_base(c) for c in have}
    courses = {c.code: c for c in kb.structure.courses}
    # elective-basket types (programme.slot_schedule): a template course of such a type is only the template's
    # example for the slot; the basket answer decides what was taken
    baskets = set(((kb.structure.programme_for(prof.get("programme_id")).model_extra or {}).get("slot_schedule") or {}))
    done, now_ = [], []
    pid = prof.get("programme_id")
    for c in kb.structure.courses:
        ts = template_semester_for(c, pid) or None  # this programme's template semester (D48)
        if not isinstance(ts, int) or _base(c.code) in have_base or \
                (ts < sem_now and effective_course_type(c, pid) in baskets):
            continue
        if ts < sem_now:
            done.append(CompletedCourse(code=c.code, grade="", term="", evidence_strength="self_declared",
                                        assumed="template"))
        elif ts == sem_now and not typed_current:
            now_.append(c.code)
    picked, unknown = [], {}
    for qid, b in sorted((basket_picks or {}).items()):
        code = b.get("code")
        if code and _base(code) not in have_base and _base(code) not in {_base(d.code) for d in done}:
            known = next((k for k in courses if _base(k) == _base(code)), code)
            done.append(CompletedCourse(code=known, grade="", term="", evidence_strength="self_declared",
                                        assumed="basket", basket=b.get("type")))
            picked.append(known)
        elif not code:
            # the slot was taken, the course is unknown: its type's usual credits count as done
            cr = sorted(int(c.credits) for c in kb.structure.courses
                        if effective_course_type(c, pid) == b.get("type")) or [0]
            unknown[b["type"]] = unknown.get(b["type"], 0) + cr[len(cr) // 2]
    notes = []
    n_template = sum(1 for c in done if c.model_extra.get("assumed") == "template")
    if n_template or now_:
        notes.append(f"no gradesheet: assumed the template's compulsory courses of semesters 1 to {sem_now - 1} "
                     f"that were not listed are passed ({n_template} courses, self-declared, no grades)"
                     + (f"; semester {sem_now} registered: {', '.join(now_)}" if now_ else "")
                     + "; upload a gradesheet to replace this")
    if picked:
        notes.append("elective baskets from the student's answers: " + ", ".join(picked))
    if unknown:
        notes.append("elective baskets taken with the course not given (credits counted as done): "
                     + ", ".join(f"{k} {v}" for k, v in sorted(unknown.items())))
    return done, now_, notes, unknown


def _term_checks(current_term: str, completed: list[CompletedCourse], backlogs: list[Backlog]) -> list[str]:
    from recommendation_system.src.terms import term_key
    try:
        now = term_key(current_term)
    except ValueError:
        return [f"current term {current_term!r} is not an engine term label"]
    out = []
    for c in completed:
        try:
            if c.term and term_key(c.term) >= now:
                out.append(f"{c.code} is graded in {c.term}, not before the current term {current_term}")
        except ValueError:
            out.append(f"{c.code}: term {c.term!r} is not an engine term label (kept as written)")
    for b in backlogs:
        try:
            if b.failed_term:
                term_key(b.failed_term)
        except ValueError:
            out.append(f"{b.code}: term {b.failed_term!r} is not an engine term label (kept as written)")
    return out


def build_records(student_id: str, state: dict[str, Any], report: dict[str, Any], cfg: dict[str, Any], now: datetime,
                  existing: dict[str, Any], kb: Any = None) -> dict[str, Any]:
    prof = state.get("profile") or {}
    if not prof.get("programme_id"):
        raise CommitError("programme is needed before the plan can be built")
    for k in ("current_year", "current_term"):
        if not prof.get(k):
            raise CommitError(f"{k.replace('_', ' ')} is needed before the plan can be built")
    led = state.get("ledger") or {}
    notes: list[str] = []
    completed, backlogs, current = [], [], []
    for r in led.get("courses") or []:
        # PS 2.2: a typed row is the student's word; a gradesheet row is grade evidence (still student-supplied)
        es = "self_declared" if led.get("source") == "manual" or r.get("typed") else "graded"
        extra = {"evidence_strength": es, **({"sheet_code": r["sheet_code"]} if r.get("sheet_code") else {})}
        if r["status"] == "completed":
            completed.append(CompletedCourse(code=r["code"], grade=r.get("grade") or "", term=r.get("term") or "",
                                             **extra))
        elif r["status"] == "backlog":
            backlogs.append(Backlog(code=r["code"], failed_term=r.get("term") or "", **extra))
        elif r["code"] not in current:
            current.append(r["code"])
    old_prof: Optional[Profile] = existing.get("profile")
    # re-onboarding that gave no courses (the goal questions only): the stored record is not emptied
    kept = old_prof is not None and not (completed or backlogs or current)
    if kept:
        completed, backlogs, current = (list(old_prof.completed_courses), list(old_prof.backlogs),
                                        list(old_prof.current_courses))
    slot_done: dict[str, int] = {}
    if led.get("source") != "gradesheet" and old_prof is None:
        # no ledger, or a typed one that may be partial: fill the template around it (a gradesheet is the record)
        a_done, a_now, a_note, slot_done = _assume_template(
            kb, prof, {c.code for c in completed} | {b.code for b in backlogs} | set(current),
            led.get("basket_picks") or {}, typed_current=bool(current))
        completed += a_done
        current += a_now
        notes += a_note
    notes += _term_checks(prof["current_term"], completed, backlogs)
    if not kept and (completed or backlogs or current or old_prof is None):
        slots, slot_notes = remaining_slots(kb, prof["programme_id"], completed)
        for typ, cr in slot_done.items():
            if typ in slots:
                slots[typ] = max(0, slots[typ] - cr)
        notes += slot_notes
    else:  # re-onboarding without a ledger: what the store already knows stands
        slots = old_prof.remaining_slot_credits
    profile = Profile(student_id=student_id, programme_id=prof["programme_id"], current_year=prof["current_year"],
                      # 0 = not known (the store's convention, D41): the engines quote no CPI-based limit from it
                      current_term=prof["current_term"], cpi=float(led.get("cpi") or (old_prof.cpi if old_prof else 0.0)),
                      completed_courses=completed, backlogs=backlogs, current_courses=current,
                      remaining_slot_credits=slots,
                      terms_remaining=old_prof.terms_remaining if old_prof else None,
                      credit_cap_overrides=old_prof.credit_cap_overrides if old_prof else {})

    # goals: onboarding's goals replace the ones onboarding set before; other goals are kept
    g = state.get("goal") or {}
    goals: Goals = existing.get("goals") or Goals(student_id=student_id)
    keep = [x for x in goals.active_goals if not x.goal_id.startswith("G_onb_")]
    years_left = None
    if prof.get("current_year"):
        years_left = 4 - int(prof["current_year"])
    new = []
    extra = g.get("secondaries") or ([g["secondary"]] if g.get("secondary") else [])
    for stream, blk in [("GOAL_PRIMARY", g.get("accepted"))] + [("GOAL_SECONDARY", b) for b in extra]:
        if blk and all(x.profile_ref != blk["goal_id"] for x in new):
            new.append(GoalInstance(goal_id=f"G_onb_{re.sub(r'[^A-Za-z0-9]+', '_', blk['goal_id'])}",
                                    profile_ref=blk["goal_id"], stream=stream, status="ACTIVE",
                                    target_date=_target_date(g.get("target_window"), now, years_left),
                                    valid_from=now))
    stack = [StreamWeight(stream="GRADUATION", weight=1.0)]
    if backlogs:
        stack.append(StreamWeight(stream="BACKLOG", weight=0.9))
    if new:
        primary_w = 0.8 if g.get("commitment") != "exploring" else 0.5
        stack.append(StreamWeight(stream="GOAL_PRIMARY", weight=primary_w))
        if len(new) > 1:
            stack.append(StreamWeight(stream="GOAL_SECONDARY", weight=0.5))
    else:
        stack.append(StreamWeight(stream="EXPLORE", weight=0.3))
    stack.append(StreamWeight(stream="WELLBEING", weight=0.4))
    goals = Goals(student_id=student_id, active_goals=keep + new, priority_stack=stack)

    # preferences
    prefs: Preferences = existing.get("preferences") or Preferences(student_id=student_id)
    prefs = prefs.model_copy(deep=True)
    prefs.student_id = student_id
    con = state.get("constraints") or {}
    if con.get("hours_per_week") is not None:
        prefs.hours_per_week = float(con["hours_per_week"])
    # per-goal hours and excluded subjects (recommender student_policy); a goal key is the goal profile id
    if con.get("goal_hours"):
        prefs.goal_hours = {str(k): float(v) for k, v in con["goal_hours"].items()}
    if "excluded_subjects" in con:
        prefs.excluded_subjects = list(con.get("excluded_subjects") or [])
    fcfg = cfg["formats"]
    ranked = ((con.get("formats") or {}).get("ranked")) or []
    if ranked:
        weights: dict[str, float] = {}
        for mode_list in fcfg["map"].values():
            for m in mode_list:
                weights.setdefault(m, fcfg["floor"])
        for i, f in enumerate(ranked):
            w = max(1.0 - i * fcfg["rank_step"], fcfg["floor"])
            for m in fcfg["map"].get(f, []):
                weights[m] = max(weights.get(m, 0.0), round(w, 3))
        prefs.format_weights = weights
        if ranked[0] == "short_videos":
            prefs.max_item_minutes = fcfg["short_video_max_minutes"]

    # mastery: small pooled prior for self-declared skills; never overwrite an existing entry
    pc = cfg["priors"]
    mastery: Mastery = existing.get("mastery") or Mastery(student_id=student_id)
    mastery = mastery.model_copy(deep=True)
    mastery.student_id = student_id
    added = {}
    by_skill: dict[str, list[dict[str, Any]]] = {}
    for e in report.get("evidence_records") or []:
        if e["label"] == "self_declared":
            by_skill.setdefault(e["skill_id"], []).append(e)
    for sid, evs in sorted(by_skill.items()):
        if sid in mastery.skills:
            continue
        n, x = 0.0, 0.0
        sc = next((e["self_confidence"] for e in evs if e.get("self_confidence") is not None), None)
        if sc is not None:
            n, x = pc["self_report_weight"], float(sc)
        elif any(e["source_kind"] != "self_report" for e in evs):
            n, x = pc["resume_weight"], 0.5
        if n <= 0:
            continue
        p = (pc["n0"] * pc["default"] + n * x) / (pc["n0"] + n)
        # basis marks a self-report prior (D41): the assessment engine weighs it as a belief, and the recommender drops
        # the mark when an estimate from evidence replaces it
        mastery.skills[sid] = SkillMastery(p_mastery=round(p, 4),
                                           basis="self_report", virtual_answers=n)
        added[sid] = {"p_mastery": round(p, 4), "from": "self_confidence" if sc is not None else "resume mention",
                      "virtual_answers": n}
    return {"profile": profile, "goals": goals, "preferences": prefs, "mastery": mastery, "mastery_added": added,
            "notes": notes}


def commit(store: OnboardingStore, rec_store: Any, session: dict[str, Any], state: dict[str, Any],
           report: dict[str, Any], cfg: dict[str, Any], now: datetime) -> dict[str, Any]:
    sid = session.get("student_id") or allocate_student_id(store)
    existing: dict[str, Any] = {}
    try:
        st = rec_store.load_inputs(sid)
        existing = {"profile": st.profile, "goals": st.goals, "preferences": st.preferences, "mastery": st.mastery}
    except FileNotFoundError:
        pass
    rec = build_records(sid, state, report, cfg, now, existing, kb=rec_store.load_kb())
    session_id = session["session_id"]
    counts = rec_store.save_profile(sid, rec["profile"], origin="onboarding", source_type="synthetic")
    rec_store.save_goals(sid, rec["goals"])
    rec_store.save_preferences(sid, rec["preferences"])
    rec_store.save_mastery(sid, rec["mastery"])
    events = []
    for topic, part in (("profile.changed", rec["profile"]), ("goal.changed", rec["goals"]),
                        ("preferences.changed", rec["preferences"]), ("evidence.recorded", rec["mastery_added"])):
        payload = part.model_dump(mode="json") if hasattr(part, "model_dump") else part
        eid = store.event(topic, sid, session_id, {"student_id": sid, "origin": "onboarding",
                                                   "summary": _summary(topic, payload)},
                          f"{session_id}:{topic}:{_h(payload)}", now)
        if eid:
            events.append(eid)
    eid = store.event("onboarding.completed", sid, session_id, {"assessment_id": report.get("assessment_id"),
                                                                "goal": report["goal"].get("catalogue_id")},
                      f"{session_id}:completed:{_h(report.get('goal'))}", now)
    if eid:
        events.append(eid)
    audit_id = store.audit(session_id, "onboarding", "onboarding.commit", "ok", now,
                           rule="student confirmed the report (review = build)",
                           diff={"student_id": sid, "profile_writes": counts.__dict__ if hasattr(counts, "__dict__")
                                 else str(counts), "goals": [g.profile_ref for g in rec["goals"].active_goals],
                                 "mastery_added": rec["mastery_added"]})
    return {"student_id": sid, "event_ids": events, "audit_id": audit_id, "mastery_added": rec["mastery_added"],
            "notes": rec["notes"], "remaining_slot_credits": rec["profile"].remaining_slot_credits,
            "goals": [g.model_dump(mode="json") for g in rec["goals"].active_goals]}


def _summary(topic: str, payload: Any) -> dict[str, Any]:
    if topic == "profile.changed":
        return {"courses": len(payload.get("completed_courses", [])), "backlogs": len(payload.get("backlogs", [])),
                "current": len(payload.get("current_courses", []))}
    if topic == "goal.changed":
        return {"goals": [g["profile_ref"] for g in payload.get("active_goals", [])]}
    if topic == "preferences.changed":
        return {"hours_per_week": payload.get("hours_per_week")}
    return {"skills": sorted(payload)}
