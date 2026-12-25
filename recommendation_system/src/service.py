"""RecommendationService: agent-facing facade over the replan pipeline.

Every mutation (goal switch, mastery evidence, preferences) is validated against the KB before
anything is written, then triggers the matching replan event, so a caller gets back the new plan,
its validation report and a plain-English diff in one call. Reads never write.

One lock per student serialises writers; the orchestrator's stage cache stays warm across calls.
"""
from __future__ import annotations

import re
import threading
from collections import defaultdict
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from .models import (Evidence, Mastery, effective_course_type, OpenCourse, Preferences, SemesterCourse, SemesterPlan, SkillMastery,
                     StudyWindow, TermPlan, TopicMastery)
from .rulebook import (Waiver, cached_rulebook, check_plan, parse_settings, parse_waivers, validate_settings,
                       validate_waivers)
from .graph import resolve_code
from .registration import check_registration
from .terms import term_key
from .replan import EVENT_STAGES, GoalSwitchError, ReplanOrchestrator, ReplanResult, switch_primary_goal
from .storage import DEFAULT_KB_ROOT, DEFAULT_STUDENTS_DIR, JSONStore, OverlayStore

DEFAULT_DATA = DEFAULT_KB_ROOT
# goal_hours and the exclusions are read by the planner (student_policy, bb8751d) but were never accepted here, so
# "never put maths in my plan" and "8 hours on X, 5 on Y" from chat failed with "unknown preference fields" (BSBE
# run ERR-008, SIM-6); only onboarding could set them
PREFERENCE_FIELDS = {"hours_per_week", "study_windows", "format_weights", "max_item_minutes", "timezone",
                     "goal_hours", "excluded_subjects", "excluded_skills", "excluded_depts", "exam_mode", "focus_skills",
                     "profile_prefs"}


def _window_hours(windows: list[dict[str, Any]]) -> float:
    """Hours in a week's study windows (days x end - start, "HH:MM")."""
    mins = lambda t: int(t[:2]) * 60 + int(t[3:5])  # noqa: E731
    return round(sum(len(w["days"]) * max(0, mins(w["end"]) - mins(w["start"])) for w in windows) / 60, 2)


class RecServiceError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


_THRESHOLDS = Path(__file__).resolve().parents[2] / "config" / "thresholds.yaml"


@lru_cache(maxsize=1)
def grade_evidence_settings() -> dict[str, Any]:
    """``mastery.grade_evidence`` from config/thresholds.yaml (RC5); defaults when absent."""
    import yaml
    defaults: dict[str, Any] = {"enabled": True, "items": 10, "default_grade": "", "grade_p": {}, "extra_course_skills": {}}
    try:
        cfg = yaml.safe_load(_THRESHOLDS.read_text(encoding="utf-8")) or {}
    except OSError:
        return defaults
    return {**defaults, **((cfg.get("mastery") or {}).get("grade_evidence") or {})}


@lru_cache(maxsize=1)
def rating_topics_per_skill() -> int:
    """``mastery.rating_topics_per_skill`` from config/thresholds.yaml (CLAUDE.md 5); 30 when absent."""
    import yaml
    try:
        cfg = yaml.safe_load(_THRESHOLDS.read_text(encoding="utf-8")) or {}
    except OSError:
        return 30
    return max(1, int((cfg.get("mastery") or {}).get("rating_topics_per_skill") or 30))


def _mastery_config(key: str) -> dict[str, Any]:
    import yaml
    return ((yaml.safe_load(_THRESHOLDS.read_text(encoding="utf-8")) or {}).get("mastery") or {}).get(key) or {}


@lru_cache(maxsize=1)
def evidence_cap_settings() -> dict[str, Any]:
    """``mastery.evidence_cap`` from config/thresholds.yaml (CLAUDE.md 5); defaults when absent."""
    import yaml
    defaults = {"enabled": True, "min_items": 20, "cap": 0.8}
    try:
        cfg = yaml.safe_load(_THRESHOLDS.read_text(encoding="utf-8")) or {}
    except OSError:
        return defaults
    return {**defaults, **((cfg.get("mastery") or {}).get("evidence_cap") or {})}


def parse_now(now: Optional[str]) -> datetime:
    if not now:
        import demo_clock  # DEMO_TODAY: the demo's date
        return demo_clock.now().astimezone()
    try:
        dt = datetime.fromisoformat(now)
    except ValueError as e:
        raise RecServiceError("INVALID_REQUEST", f"now must be ISO-8601, got {now!r}") from e
    return dt if dt.tzinfo else dt.astimezone()


def _issue(i) -> dict[str, Any]:
    out = {"code": i.code, "message": i.message, "ref": i.ref}
    if i.details:
        out["details"] = i.details
    return out


def result_to_dict(res: ReplanResult, include_plan: bool = True) -> dict[str, Any]:
    out = {
        "event": res.event, "stages_run": res.stages_run, "committed": res.committed,
        "plan_version": res.plan.plan_version, "validation_ok": res.validation.ok,
        "plan_scope": res.plan.scope, "deferred_rules": res.plan.deferred_rules,
        "validation": [_issue(i) for i in res.validation.issues],
        "rule_warnings": [_issue(i) for i in res.validation.warnings],
        "rulebook": res.validation.rulebook,
        "verification": res.plan.semester_plan.verification,
        "diff": res.diff.model_dump(mode="json"),
        "dropped_candidates": [{"cand_id": c, "reason": r} for c, r in res.dropped_candidates],
    }
    if res.calendar_sync is not None:
        out["calendar_sync"] = res.calendar_sync
    if include_plan:
        out["plan"] = res.plan.model_dump(mode="json")
    return out


class LazyCalendarLink:
    """The Calendar Object as this recommender's calendar, built on first use (agent_gateway.bridge.CalendarLink)
    so a host that replaces it (the gateway) never starts a second calendar."""

    def __init__(self, students_dir: Optional[str] = None):
        self.students_dir = students_dir
        self._link: Any = None

    def _get(self) -> Any:
        if self._link is None:
            from agent_gateway.bridge import CalendarLink
            from agent_gateway.calendar_tools import CalendarBundle
            self._link = CalendarLink(CalendarBundle(students_dir=self.students_dir))
        return self._link

    def load(self, student_id: str) -> Any:
        return self._get().load(student_id)

    def commit_plan(self, student_id: str, plan: Any, now: Any) -> dict[str, Any]:
        return self._get().commit_plan(student_id, plan, now)


class RecommendationService:
    def __init__(self, data_dir: Optional[str] = None, students_dir: Optional[str] = None, store: Any = None,
                 calendar_students_dir: Optional[str] = None):
        """store: any store (JSONStore, PgStore, OverlayStore). Without one: data_dir is the KB root (with kb/) and
        students_dir the per-student files (default <data_dir>/students when a data_dir is given). With neither
        directory, DATABASE_URL selects the Postgres store; otherwise the shared JSON samples in
        data/student_state/samples/recommendation are used.

        The calendar is always the Calendar Object (D36). Unless the store already has a ``calendar_source`` (the
        gateway sets one; an overlay reads its base's), one is attached here, over ``calendar_students_dir``
        (default: the Calendar Object's own student files), created on first use."""
        import os
        import backend.app.db.database  # noqa: F401  (ensures .env is loaded)

        if store is None and data_dir is None and students_dir is None and os.getenv("DATABASE_URL"):
            from .pg_store import PgStore
            store = PgStore(os.environ["DATABASE_URL"])
        if store is None:
            if data_dir is None and students_dir is None:
                students_dir = str(DEFAULT_STUDENTS_DIR)
            store = JSONStore(data_dir or DEFAULT_DATA, students_dir)
        self.store = store
        if getattr(store, "calendar_source", None) is None and not isinstance(store, OverlayStore):
            store.calendar_source = LazyCalendarLink(calendar_students_dir)
        self.orch = ReplanOrchestrator(self.store)
        # called with (student_id, Preferences) after preferences change; the gateway points it at the calendar
        self.preferences_sink: Any = None
        self._locks: dict[str, threading.RLock] = defaultdict(threading.RLock)
        self._guard = threading.Lock()

    def _lock(self, sid: str) -> threading.RLock:
        with self._guard:
            return self._locks[sid]

    def _student(self, sid: str):
        try:
            return self.store.load_student(sid)
        except FileNotFoundError as e:
            raise RecServiceError("NOT_FOUND", str(e)) from e

    def _need(self, student_id: str, *needs: str) -> Any:
        """Onboarding gates, hardcoded here so every caller (chat, gateway, web) meets them. The message is what the
        model reads: it tells the student what to do. TODO(UI): a goal-selection screen and a study-hours field."""
        st = self._student(student_id)
        if "goal" in needs and not st.goals.current():
            raise RecServiceError("GOAL_NEEDED", "The student has no goal yet, so nothing can be planned. Ask them to "
                                  "choose one (a long-term goal with switch_goal, or a short-term one with "
                                  "add_short_goal), in this chat or on the goal-selection screen.")
        return st

    # ------------------------------------------------------------------ planning
    def replan(self, student_id: str, event: str = "initial", now: Optional[str] = None, dry_run: bool = False,
               include_plan: bool = True) -> dict[str, Any]:
        if event not in EVENT_STAGES:
            raise RecServiceError("INVALID_REQUEST", f"event must be one of {sorted(EVENT_STAGES)}")
        self._need(student_id, "goal")
        with self._lock(student_id):
            res = self.orch.handle(student_id, event, parse_now(now), commit=not dry_run)
        return result_to_dict(res, include_plan)

    def get_plan(self, student_id: str, version: Optional[int] = None, part: str = "all") -> dict[str, Any]:
        st = self._need(student_id, "goal")
        plan = (st.plans.current() if version is None
                else next((p for p in st.plans.plans if p.plan_version == version), None))
        if plan is None:
            raise RecServiceError("NOT_FOUND", f"no plan {'yet' if version is None else f'version {version}'} for "
                                               f"{student_id}; plan the courses first (replan event plan.requested)")
        d = plan.model_dump(mode="json")
        # Titles go in the response only (the stored plan keeps codes): without them the chat looked up each of a
        # six-term plan's ~30 courses one by one, four extra model rounds (~80 s) on "Plan my next semesters".
        courses = self.orch.engine.graph.courses
        for term in (d.get("semester_plan") or {}).get("terms") or []:
            for c in term.get("courses") or []:
                if c.get("code") in courses:
                    c["title"] = courses[c["code"]].title
        if part == "semester":
            d = {k: d[k] for k in ("plan_version", "created_at", "trigger", "active_goal_refs", "semester_plan")}
        elif part == "weekly":
            d = {k: d[k] for k in ("plan_version", "created_at", "trigger", "active_goal_refs", "weekly_plan")}
        return {"student_id": student_id, "current_plan_version": st.plans.current_plan_version, "plan": d}

    def has_week(self, student_id: str) -> bool:
        """Whether the student has asked for a week: the current plan carries scheduled items. A plan of courses
        only (plan.requested) has none, and a calendar edit must not build a week the student did not ask for."""
        plan = self._student(student_id).plans.current()
        return bool(plan and plan.weekly_plan.items)

    def revert_plan(self, student_id: str, to_version: int, now: Optional[str] = None) -> dict[str, Any]:
        """Undo a replan: an earlier plan version becomes current again, as a NEW version (trigger REVERT; nothing is
        deleted, the reverted-from version is closed like any superseded plan). The old plan is validated against the
        student's current state first; it is refused if it no longer passes (e.g. a course on it was completed since)."""
        from .replan import _rule_id, deferred_rules
        t = parse_now(now)
        with self._lock(student_id):
            st = self._student(student_id)
            old = next((p for p in st.plans.plans if p.plan_version == int(to_version)), None)
            if old is None:
                raise RecServiceError("NOT_FOUND", f"no plan version {to_version} for {student_id}")
            if old.plan_version == st.plans.current_plan_version:
                raise RecServiceError("INVALID_REQUEST", f"version {to_version} is already the current plan")
            eng = self.orch.engine
            plan = old.model_copy(deep=True)
            plan.plan_version, plan.created_at, plan.valid_from, plan.invalid_at = st.plans.current_plan_version + 1, t, t, None
            plan.trigger = "REVERT"
            report = eng.validate(plan, st, eng.stage_gap(st), t)
            blocking = [i for i in report.issues if not (plan.scope == "first" and
                                                         (_rule_id(i) in deferred_rules() or i.code in deferred_rules()))]
            if blocking:
                raise RecServiceError("INVALID_REQUEST", "that earlier plan no longer passes the rules: "
                                      + "; ".join(i.message[:120] for i in blocking[:3]))
            for p in st.plans.plans:
                if p.invalid_at is None:
                    p.invalid_at = t
            st.plans.plans.append(plan)
            st.plans.current_plan_version = plan.plan_version
            self.store.save_plans(student_id, st.plans)
            sync = self.store.calendar_source.commit_plan(student_id, plan, t) if self.store.calendar_source else None
        return {"student_id": student_id, "plan_version": plan.plan_version, "reverted_to": int(to_version),
                "committed": True, "calendar_sync": sync}

    def list_plans(self, student_id: str) -> dict[str, Any]:
        st = self._student(student_id)
        return {"student_id": student_id, "current_plan_version": st.plans.current_plan_version,
                "plans": [{"plan_version": p.plan_version, "trigger": p.trigger, "created_at": p.created_at,
                           "valid_from": p.valid_from, "invalid_at": p.invalid_at,
                           "active_goal_refs": p.active_goal_refs} for p in st.plans.plans]}

    def explain_item(self, student_id: str, rec_id: str, version: Optional[int] = None) -> dict[str, Any]:
        """Why a weekly item or semester course is in the plan: its reason trace and rule ids."""
        plan = self.get_plan(student_id, version)["plan"]
        for it in (plan.get("weekly_plan") or {}).get("items", []):
            if rec_id in (it["rec_id"], it["ref_id"], it.get("event_id")):
                return {"kind": "weekly_item", "item": it, "reason_trace": it["reason_trace"]}
        for term in plan["semester_plan"]["terms"]:
            for c in term["courses"] + term["open_courses"]:
                if rec_id in (c.get("code"), c.get("resource_id")):
                    return {"kind": "semester_course", "term": term["term"], "item": c, "why": c.get("why"),
                            "reason_trace": c.get("reason_trace")}
        raise RecServiceError("NOT_FOUND", f"{rec_id!r} is not in plan version {plan['plan_version']}")

    def get_gaps(self, student_id: str, now: Optional[str] = None) -> dict[str, Any]:
        """Skills below target. A goal skill absent from ``gaps`` is met, unless it is in ``excluded_skills``: the
        student excluded its subject, so it is neither met nor planned (readers must not count it as met)."""
        from .student_policy import filter_gap_set
        st = self._need(student_id, "goal")
        eng = self.orch.engine
        gaps, excluded = filter_gap_set(eng.gap_engine.compute(st.profile, st.goals, st.mastery,
                                                               skill_set=st.skill_set), st.preferences)
        hours = eng.topic_plan(st, parse_now(now)).hours_by_skill
        rows = sorted(({"skill_id": g.skill_id, "target": g.target, "current": g.current, "gap": g.gap,
                        "stream": g.stream, "goal_id": g.goal_id, "essential": g.essential,
                        "hours_needed": hours.get(g.skill_id, 0.0), "start": g.start, "due": g.due}
                       for g in gaps.values()), key=lambda r: -r["gap"])
        return {"student_id": student_id, "count": len(rows), "gaps": rows, "excluded_skills": excluded}

    def quiz_topic(self, student_id: str, topic_id: str) -> dict[str, Any]:
        """A course topic, its required prerequisites with the student's mastery of each, the first one not mastered
        yet, and the other topics of its course (skill_set.quiz_topic, D132). Read only."""
        from .skill_set import quiz_topic
        st = self._student(student_id)
        try:
            return {"student_id": student_id, **quiz_topic(self.orch.engine.graph, st.mastery, topic_id)}
        except KeyError:
            raise RecServiceError("NOT_FOUND", f"no topic {topic_id!r}") from None
        except ValueError as e:
            raise RecServiceError("INVALID_REQUEST", str(e)) from None

    def find_topics(self, student_id: str, query: str, limit: int = 5) -> dict[str, Any]:
        """Course topics matching typed words, the student's current courses first (skill_set.find_course_topics,
        D132). Read only, no model."""
        from .skill_set import find_course_topics
        st = self._student(student_id)
        hits = find_course_topics(self.orch.engine.graph, query, list(st.profile.current_courses), limit)
        return {"student_id": student_id, "query": query, "hits": hits}

    def quiz_skills(self, student_id: str, now: Optional[str] = None) -> dict[str, Any]:
        """The skills a quiz should cover, in order: the skill set's skills with work left, without non-course
        skills or excluded subjects, prerequisites first, then by deadline (skill_set.quiz_order, D130). Read-only;
        the assessment engine's default scope."""
        from .skill_set import quiz_order
        from .student_policy import filter_gap_set
        st = self._student(student_id)
        eng = self.orch.engine
        today = parse_now(now).date()
        gaps, _ = filter_gap_set(eng.gap_engine.compute(st.profile, st.goals, st.mastery, today=today,
                                                        skill_set=st.skill_set), st.preferences)
        rows = quiz_order(eng.graph, gaps, eng.skill_object(st), today)
        return {"student_id": student_id, "count": len(rows), "skills": rows}
    def hours_options(self, student_id: str, now: Optional[str] = None) -> dict[str, Any]:
        """If the plan does not fit the student's weekly hours: the smallest larger budget that does (D136)."""
        from .hours_options import hours_options
        st = self._need(student_id, "goal", "hours")
        eng = self.orch.engine
        t = parse_now(now)
        return {"student_id": student_id, **hours_options(eng, st, t, eng.stage_gap(st, t))}

    def get_skill_progress(self, student_id: str) -> dict[str, Any]:
        """The skill object as the student sees it: each committed skill with its topics. A topic shows its mastery
        (from questions only) and whether it is completed (mastery at the threshold); a skill shows topics completed
        out of its topics and its own mastery. Studying moves neither. ``hours_left`` (topic and skill) is the study time
        still to schedule: the plan's own figure (skill_set.topic_hours_left). Read only."""
        from .skill_set import topic_completed, topic_hours_left, topic_mastery
        st = self._student(student_id)
        eng = self.orch.engine
        g = eng.graph
        obj = eng.skill_object(st)
        done, entry = eng.calendar_view(st).done_study_minutes(), {t.topic_id: t for t in obj.topics}
        by_skill: dict[str, list[str]] = {}
        for t in obj.topics:
            for k in t.skills:
                by_skill.setdefault(k, []).append(t.topic_id)
        skills = []
        for e in obj.skills:
            topics = [{"topic_id": tid, "title": g.topics[tid].title, "mastery": round(topic_mastery(g, st.mastery, tid), 3),
                       "completed": topic_completed(g, st.mastery, tid),
                       "hours_left": topic_hours_left(g, st.mastery, tid, done.get(tid, 0.0), entry[tid].prep,
                                                      st.profile.learning_rate)} for tid in by_skill.get(e.skill_id, [])
                      if tid in g.topics]
            sm = st.mastery.skill(e.skill_id)
            skills.append({"skill_id": e.skill_id, "sources": e.sources, "target_level": e.target_level,
                           "level": sm.level_estimate, "mastery": sm.p_mastery, "due": e.due,
                           "topics_completed": sum(t["completed"] for t in topics), "topics_total": len(topics),
                           "hours_left": round(sum(t["hours_left"] for t in topics), 2),
                           "topics": topics})
        return {"student_id": student_id, "skills": skills}

    @staticmethod
    def _slot_for(course: Any, programme_id: Optional[str]) -> str:
        """The slot a course fills for a student of ``programme_id``. Catalogue rows not tagged branch-relative carry
        a raw "DE" whatever the student's branch; as an elective they are a DE only from the student's own
        department, else an OE (D137)."""
        from .models import branch_relative, student_dept_of
        typ = effective_course_type(course, programme_id)
        if typ in ("DE", "OE") and programme_id and not branch_relative(course):
            typ = "DE" if (course.dept or "").upper() == student_dept_of(programme_id) else "OE"
        return typ

    def course_slots(self, student_id: str, codes: list[str]) -> dict[str, Any]:
        """Which slot each named course fills for this student (DC, DE, OE, IC, HSS, ESO, ...). Read only."""
        st = self._student(student_id)
        g = self.orch.engine.graph
        pid = st.profile.programme_id
        out = {}
        for code in codes[:10]:
            c = g.courses.get(code.upper().replace(" ", ""))
            out[code] = None if c is None else {"code": c.code, "title": c.title, "dept": c.dept,
                                                "slot": self._slot_for(c, pid), "credits": c.credits}
        return {"student_id": student_id, "programme_id": pid, "courses": out}

    def elective_options(self, student_id: str, slot: Optional[str] = None, topic: Optional[str] = None,
                         limit: int = 6, now: Optional[str] = None) -> dict[str, Any]:
        """Institute courses that close the student's goal-skill gaps, grouped by the elective slot each fills FOR
        THIS STUDENT (effective_course_type: an own-department course is a DE, another department's an OE). Read
        only. ``slot`` "DE" / "OE" limits the groups; ``topic`` ("machine learning") keeps courses whose title or
        skills mention it. Ranked by how much of the goal gap a course closes, eligible courses first."""
        from .semester_solver import remaining_slot_credits
        from .student_policy import filter_gap_set
        want = [s for s in ("DE", "OE") if not slot or slot.upper() in (s, "ANY", "BOTH")]
        if not want:
            raise RecServiceError("INVALID_REQUEST", "slot must be DE, OE or left out")
        st = self._student(student_id)
        eng = self.orch.engine
        g = eng.graph
        p = st.profile
        pid = p.programme_id
        today = parse_now(now).date()
        gaps, _ = filter_gap_set(eng.gap_engine.compute(p, st.goals, st.mastery, today, st.skill_set), st.preferences)
        done = set(p.completed_codes)
        current = set(p.current_courses or [])
        plan = st.plans.current()
        in_plan = {c.code: t.term for t in (plan.semester_plan.terms if plan and plan.semester_plan else [])
                   for c in t.courses}
        # topic: "machine learning", or alternatives "finance | quant"; a word matches by its stem ("financ" in
        # "financial"); a few short forms stand for their subjects
        alias = {"ml": [["machine", "learning"]], "ai": [["artificial", "intelligence"], ["machine", "learning"]],
                 "dsa": [["algorithms"]], "nlp": [["language"]], "cv": [["vision"]], "dl": [["deep", "learning"]],
                 "quant": [["quantitative"], ["financ"], ["stochastic"], ["probabil"]],
                 "finance": [["financ"]], "fintech": [["financ"]], "stats": [["statistic"]]}
        alts: list[list[str]] = []
        for part in (topic or "").lower().split("|"):
            ws = [w for w in re.findall(r"[a-z0-9]+", part) if len(w) > 1]
            if len(ws) == 1 and ws[0] in alias:
                alts += alias[ws[0]]
            elif ws:
                alts.append([x for w in ws for x in (alias[w][0] if w in alias else [w[:6] if len(w) > 7 else w])])

        def leaves(expr: Any) -> list[str]:
            if isinstance(expr, str):
                return [expr]
            if isinstance(expr, dict):
                return [x for v in expr.values() for x in leaves(v)]
            if isinstance(expr, list):
                return [x for v in expr for x in leaves(v)]
            return []

        squash = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())  # noqa: E731 - "Lear ning" in the catalogue
        groups: dict[str, list[dict[str, Any]]] = {s: [] for s in want}
        for code, course in g.courses.items():
            typ = self._slot_for(course, pid)
            if typ not in groups or code in done or code in current or not course.offered_in:
                continue
            if any(a in done for a in course.anti_req):
                continue
            teaches = g.course_skills(code)
            score, builds = 0.0, []
            for sid, t in teaches.items():
                ge = gaps.get(sid)
                if ge is None or ge.raw_gap <= 0:
                    continue
                score += float(t.weight or 0) * ge.raw_gap * (2.0 if getattr(ge, "essential", False) else 1.0)
                builds.append((float(t.weight or 0), g.skills[sid].name if sid in g.skills else sid))
            if alts:
                text = squash(" ".join([course.title] + [g.skills[s].name for s in teaches if s in g.skills]))
                if not any(all(w in text for w in alt) for alt in alts):
                    continue
            elif score <= 0:
                continue  # without a topic, only courses that close a goal gap
            eligible = g.prereqs_satisfied(code, done | current)
            missing = [] if eligible else sorted({c for c in leaves(course.prereq_expr) if c not in done | current})
            groups[typ].append({
                "code": code, "title": course.title, "slot": typ, "credits": course.credits,
                "offered_in": list(course.offered_in), "eligible": eligible, "missing_prereqs": missing[:4],
                "in_plan_term": in_plan.get(code),
                "builds": [n for _, n in sorted(builds, reverse=True)[:4]],
                "teaches": [g.skills[k].name for k, _ in sorted(teaches.items(), key=lambda kv: -float(kv[1].weight or 0))
                            if k in g.skills][:4],
                "title_match": any(all(w in squash(course.title) for w in alt) for alt in alts),
                "fit": round(score, 3)})
        need = remaining_slot_credits(g, p)
        out_groups = {}
        for s, rows in groups.items():
            rows.sort(key=lambda r: (not r["title_match"], not r["eligible"], -r["fit"], r["code"]))
            out_groups[s] = {"credits_left": need.get(s), "total_matches": len(rows), "courses": rows[:max(1, limit)]}
        return {"student_id": student_id, "programme_id": pid, "topic": topic or None,
                "goal_skills_open": len([x for x in gaps.values() if x.raw_gap > 0]), "groups": out_groups,
                "rule": "own-department courses fill department-elective (DE) credits; other departments' courses "
                        "fill open-elective (OE) credits"}

    def skill_suggestions(self, student_id: str) -> dict[str, Any]:
        """Skills the student can add now: below target, not in the weekly plan, and with at least one topic of
        their goals whose prerequisite topics are all met. Largest gap first; an empty list means none are left."""
        from .student_policy import filter_gap_set
        st = self._student(student_id)
        eng = self.orch.engine
        graph = eng.graph
        gaps, _ = filter_gap_set(eng.gap_engine.compute(st.profile, st.goals, st.mastery), st.preferences)
        plan = st.plans.current()
        week = plan.weekly_plan if plan else None
        planned = {k for i in (week.items if week else []) for k in i.skill_ids}
        goals = {g.profile_ref for g in st.goals.current()}
        thr = graph.rules.weak_prereq_threshold

        def level(tid: str) -> float:
            tm = st.mastery.topics.get(tid)
            if tm is not None:
                return tm.p_mastery
            skills = graph.topic_skills(tid)
            return sum(st.mastery.skill(s).p_mastery for s in skills) / len(skills) if skills else 0.0

        rows = []
        for g in sorted(gaps.values(), key=lambda g: (not g.essential, -g.gap, g.skill_id)):
            if g.skill_id in planned:
                continue
            for tid, _ in sorted(graph.topics_by_skill.get(g.skill_id, [])):
                topic = graph.topics[tid]
                other = getattr(topic, "workbook_goal", None)
                if (other and goals and other not in goals) or any(level(p) < thr for p in topic.prereq_topics):
                    continue
                if not graph.resources_by_topic.get(tid) and not graph.practice_by_topic.get(tid):
                    continue  # nothing to study it with
                rows.append({"skill_id": g.skill_id, "name": graph.skills[g.skill_id].name, "essential": g.essential,
                             "current": g.current, "target": g.target, "starts_with": topic.title,
                             "prerequisites": [{"topic_id": p, "name": graph.topics[p].title, "met": True}
                                               for p in topic.prereq_topics]})
                break
        return {"student_id": student_id, "suggestions": rows, "focus_skills": st.preferences.focus_skills,
                "excluded_skills": st.preferences.excluded_skills}

    def rating_topics(self, student_id: str) -> dict[str, Any]:
        """The topics to ask the student to rate 0-5 after choosing a goal: per goal skill, its topics, leaving out
        topics of courses they are taking now (they are taught there), topics they rated for an earlier goal and
        skills a grade or a quiz already covers.

        ``skills`` are the ones the goals need (essential, or optional ones the student already added); the degree's
        own skills are not asked, though they are in the gaps. Each skill, optional ones too, lists its main topics
        only (``mastery.rating_topics_per_skill``, 30). ``optional``
        are the goal profiles' optional skills not added yet (D193): the student may add some with
        ``choose_optional_skills``, and only then are they planned and rated."""
        from .student_policy import exclusions, filter_gap_set
        st = self._need(student_id, "goal")
        g = self.orch.engine.graph
        gaps, _ = filter_gap_set(self.orch.engine.gap_engine.compute(st.profile, st.goals, st.mastery), st.preferences)
        now_courses = set(st.profile.current_courses)
        cap = rating_topics_per_skill()

        def topics(sk: str) -> list[dict[str, str]]:
            """The skill's main topics, at most ``cap``: heaviest first, then the ones most other topics build on.
            A title taught in several courses is asked once."""
            ranked = sorted(((t, teach) for t, teach in g.topics_by_skill.get(sk, [])
                             if g.topics[t].course_code not in now_courses and t not in st.mastery.topics),  # rated before: not asked again
                            key=lambda x: (-x[1].weight, -len(g.dependents.get(x[0], ())), x[0]))
            out, seen = [], set()
            for t, _ in ranked:
                title = g.topics[t].title
                if title.casefold() in seen:
                    continue
                seen.add(title.casefold())
                out.append({"topic_id": t, "title": title})
                if len(out) >= cap:
                    break
            return out
        offers = self._optional_offers(st)
        # the first check after a goal is set asks about that goal's skills only: the degree's skills are in the
        # gaps too (the planner needs them), but grades already set where the student starts on those
        from .models import goal_requirements
        goal_skills = {r.skill_id for goal in st.goals.current()
                       for r in goal_requirements(g.goal_profiles.get(goal.profile_ref), goal)}
        rows = []
        for sk in sorted(gaps, key=lambda k: -gaps[k].gap):
            sm = st.mastery.skill(sk)
            if sk not in goal_skills or sk in offers or sm.has_theory or sm.has_practice:
                continue
            if tops := topics(sk):
                rows.append({"skill_id": sk, "name": g.skills[sk].name, "essential": True, "topics": tops})
        excluded = exclusions(st.preferences).skills
        optional = [{"skill_id": sk, "name": g.skills[sk].name, "essential": False, "goals": names, "topics": tops}
                    for sk, names in offers.items() if sk not in excluded and (tops := topics(sk))]
        # the main goal's name, for a rating screen opened without the goal step (from the chat or onboarding)
        longs = [x for x in st.goals.current() if x.horizon == "long"]
        main = next((x for x in longs if x.stream == "GOAL_PRIMARY"), longs[0] if longs else None)
        gp = g.goal_profiles.get(main.profile_ref) if main else None
        return {"student_id": student_id, "scale": "0 = never seen it ... 5 = very confident", "skills": rows,
                "optional": optional, "goal": gp.name if gp else None}

    def _optional_offers(self, st: Any) -> dict[str, list[str]]:
        """skill_id -> the names of the student's long-term goals whose profile lists it as optional and that have
        not added it to their own skills. A skill another goal needs anyway is not offered."""
        from .models import goal_requirements
        g, out = self.orch.engine.graph, {}
        needed = {r.skill_id for goal in st.goals.current()
                  for r in goal_requirements(g.goal_profiles.get(goal.profile_ref), goal) if r.essential}
        for goal in st.goals.current():
            gp = g.goal_profiles.get(goal.profile_ref)
            if goal.horizon != "long" or gp is None:
                continue
            added = {r.skill_id for r in goal.skills}
            for r in gp.requirements:
                if not r.essential and r.skill_id not in added | needed and r.skill_id in g.skills:
                    out.setdefault(r.skill_id, []).append(gp.name)
        return out

    def choose_optional_skills(self, student_id: str, skill_ids: list[str], now: Optional[str] = None,
                               replan: bool = True) -> dict[str, Any]:
        """The student's pick of their goals' optional skills (D193). Each picked skill is added to the skills of
        every long-term goal whose profile lists it as optional, at full weight; every such goal is then marked
        as chosen, so the optional skills not picked leave its plan. Picking none is a choice too. Adding a skill
        that is already added changes nothing."""
        from .models import GoalRequirement
        g = self.orch.engine.graph
        when = parse_now(now)
        with self._lock(student_id):
            st = self._need(student_id, "goal")
            # an optional skill added before is still a valid pick: picking it again changes nothing
            have = {r.skill_id for x in st.goals.current() for r in x.skills}
            bad = sorted(set(skill_ids) - set(self._optional_offers(st)) - have)
            if bad:
                raise RecServiceError("INVALID_REQUEST", f"not an optional skill of the student's goals: {bad}")
            added, changed = [], False
            for goal in st.goals.current():
                gp = g.goal_profiles.get(goal.profile_ref)
                if goal.horizon != "long" or gp is None or not any(not r.essential for r in gp.requirements):
                    continue
                have = {r.skill_id for r in goal.skills}
                for r in gp.requirements:
                    if not r.essential and r.skill_id in skill_ids and r.skill_id not in have:
                        goal.skills.append(GoalRequirement(skill_id=r.skill_id, target_level=r.target_level))
                        added.append({"goal_id": goal.goal_id, "skill_id": r.skill_id})
                        changed = True
                changed |= not goal.optional_chosen
                goal.optional_chosen = True
            if changed:
                self.store.save_goals(student_id, st.goals)
            out: dict[str, Any] = {"student_id": student_id, "added": added, "changed": changed}
            if replan and changed:
                out["replan"] = result_to_dict(self.orch.handle(student_id, "goal.changed", when, commit=True))
        return out

    def rate_topics(self, student_id: str, ratings: list[dict[str, Any]], now: Optional[str] = None,
                    replan: bool = True) -> dict[str, Any]:
        """Starting mastery from the student's own 0-5 ratings of topics (``mastery.self_rating`` maps a rating to a
        value, all below the mastery bar). It sets the topic, and a skill's value to the mean of its rated topics. A
        skill with a grade or a quiz is left alone: only questions move it from there."""
        scale = {int(k): float(v) for k, v in _mastery_config("self_rating").items()}
        g = self.orch.engine.graph
        bad = [r for r in ratings if r.get("topic_id") not in g.topics or int(r.get("rating", -1)) not in scale]
        if bad or not ratings:
            raise RecServiceError("INVALID_REQUEST", f"each rating needs a KB topic_id and rating 0-5; bad: {bad}")
        when = parse_now(now)
        with self._lock(student_id):
            st = self._student(student_id)
            m: Mastery = self.store.load_inputs(student_id).mastery
            by_skill: dict[str, list[float]] = {}
            done, skipped = [], []
            for r in ratings:
                tid, p = r["topic_id"], scale[int(r["rating"])]
                if g.topics[tid].course_code in st.profile.current_courses:
                    skipped.append({"topic_id": tid, "why": "in a course taken now"})
                    continue
                m.topics[tid] = (m.topics.get(tid) or TopicMastery()).model_copy(update={"p_mastery": p})
                for sk in g.topic_skills(tid):
                    by_skill.setdefault(sk, []).append(p)
                done.append(tid)
            for sk, ps in by_skill.items():
                cur = m.skills.get(sk) or SkillMastery()
                if cur.has_theory or cur.has_practice:
                    continue
                m.skills[sk] = cur.model_copy(update={"p_mastery": round(sum(ps) / len(ps), 4),
                                                      "basis": "self_report", "virtual_answers": len(ps)})
            self.store.save_mastery(student_id, m)
            out: dict[str, Any] = {"student_id": student_id, "rated": done, "skipped": skipped}
            if replan and st.goals.current():
                out["replan"] = result_to_dict(self.orch.handle(student_id, "evidence.recorded", when, commit=True))
        return out

    def get_record(self, student_id: str) -> dict[str, Any]:
        """The student's academic record as the planner holds it: completed courses with grade, term, credits and
        evidence strength, the courses being taken now, the credits still to fill per slot, and the open short-term
        goals (D129) with each skill's level against its target. Read only."""
        from .terms import planning_profile
        st = self._student(student_id)
        kb = self.orch.engine.graph.courses
        # past its term's end the stored term is over (the planner's rule, replan.py): its courses count as taken
        # and the record shows the next term, so the Goals page, the timeline and the plan name the same semester
        p = planning_profile(st.profile, parse_now(None).date())
        rolled = p.current_term != st.profile.current_term
        credits = lambda code: getattr(kb.get(code), "credits", 0) or 0  # noqa: E731
        done = [{"code": c.code, "grade": c.grade, "term": c.term, "credits": credits(c.code),
                 "evidence_strength": getattr(c, "evidence_strength", "graded")} for c in p.completed_courses]
        skills = self.orch.engine.graph.skills
        short = [{"goal_id": x.goal_id, "target_date": x.target_date.isoformat() if x.target_date else None,
                  "skills": [{"skill_id": r.skill_id, "name": skills[r.skill_id].name, "target_level": r.target_level,
                              "level": st.mastery.skill(r.skill_id).level_estimate}
                             for r in x.skills if r.skill_id in skills]}
                 for x in st.goals.current() if x.horizon == "short"]
        long_refs = [x.profile_ref for x in st.goals.current() if x.horizon != "short"]
        long_dates = {x.profile_ref: x.target_date.isoformat() if x.target_date else None
                      for x in st.goals.current() if x.horizon != "short"}
        plan = st.plans.current()
        # where the student is on the goal -> plan -> schedule path
        return {"student_id": student_id, "short_goals": short, "goals": long_refs, "goal_dates": long_dates, "goal_set": bool(long_refs),
                "plan_exists": plan is not None,
                "plan_stale": plan is not None and sorted(plan.active_goal_refs) != sorted(
                    x.profile_ref for x in st.goals.current()),
                "schedule_exists": bool(plan and plan.weekly_plan and plan.weekly_plan.items),
                "programme_id": p.programme_id, "current_year": p.current_year,
                "current_term": p.current_term, "cpi": p.cpi,
                "completed": done, "completed_credits": sum(c["credits"] for c in done),
                "current": [{"code": c, "credits": credits(c)} for c in p.current_courses] or (
                    # a new term with nothing registered yet: the courses the plan puts in it, marked as planned
                    [{"code": c.code, "credits": credits(c.code), "planned": True}
                     for t in (plan.semester_plan.terms if rolled and plan and plan.semester_plan else [])
                     if t.term == p.current_term for c in t.courses]),
                "term_rolled_from": st.profile.current_term if rolled else None,
                "hours_per_week": st.preferences.hours_per_week, "profile_prefs": st.preferences.profile_prefs,
                "study_windows": [w.model_dump(mode="json") for w in st.preferences.study_windows],
                "remaining_slot_credits": dict(p.remaining_slot_credits or {}),
                "programme_total_credits": self.orch.engine.graph.programme_for(p.programme_id).total_credits_required}

    def capstone_context(self, student_id: str) -> dict[str, Any]:
        """What a capstone project is written from (D79): the active goal, its essential skills, the courses being
        taken and done that teach them, and the goal track's resources. Read only."""
        from .weekly_blocks import TRACK_REF
        st = self._student(student_id)
        g = self.orch.engine.graph
        goal = next(iter(st.goals.current()), None)
        gp = g.goal_profiles.get(goal.profile_ref) if goal else None
        skills = [r.skill_id for r in (gp.requirements if gp else []) if r.essential]
        name = lambda sid: getattr(g.skills.get(sid), "name", sid)  # noqa: E731
        title = lambda code: getattr(g.courses.get(code), "title", code)  # noqa: E731
        teaching = lambda codes: [f"{c} {title(c)}" for c in codes  # noqa: E731
                                  if any(s in g.course_skills(c) for s in skills)]
        src = getattr(g, "weekly_sources", None)
        m = TRACK_REF.match(goal.profile_ref) if goal else None
        res_ids, _ = src.for_track(m.group(1)) if (src and m) else ([], "")
        return {"student_id": student_id, "goal_id": goal.goal_id if goal else None,
                "goal": gp.name if gp else (goal.profile_ref if goal else None),
                "goal_skills": [name(s) for s in skills][:8], "programme_id": st.profile.programme_id,
                "current_courses": [f"{c} {title(c)}" for c in st.profile.current_courses],
                "completed_relevant": teaching(sorted(st.profile.completed_codes))[:8],
                "track_resources": [src.goal_resources[r]["name"] for r in res_ids][:6] if src else []}

    def record_practice_signal(self, student_id: str, course_code: str, share_correct: Optional[float],
                               answered: int, struggled: bool, at: Optional[str] = None) -> dict[str, Any]:
        """A finished practice set's outcome (D79): stored for ordering quiz suggestions only. Never mastery
        evidence, no replan."""
        saver = getattr(self.store, "save_practice_signal", None)
        if not callable(saver):
            return {"recorded": False, "note": "this store keeps no practice signals"}
        doc = saver(student_id, course_code, {"share_correct": share_correct, "answered": int(answered),
                                              "struggled": bool(struggled), "at": at})
        return {"recorded": True, "course_code": course_code, "signals": doc}

    # ------------------------------------------------------------------ mutations (+ replan)
    def switch_goal(self, student_id: str, new_profile_ref: str, new_goal_id: str,
                    target_date: str, now: Optional[str] = None, dry_run: bool = False
                    ) -> dict[str, Any]:
        self._student(student_id)
        when = parse_now(now)
        if not target_date:  # every goal has a deadline
            raise RecServiceError("INVALID_REQUEST", "a goal needs a target_date (YYYY-MM-DD)")
        try:
            td = date.fromisoformat(target_date)
        except ValueError as e:
            raise RecServiceError("INVALID_REQUEST", f"target_date must be YYYY-MM-DD, got {target_date!r}") from e
        with self._lock(student_id):
            if dry_run:
                raise RecServiceError("INVALID_REQUEST", "switch_goal writes goals.json; dry_run is not supported "
                                                         "(use recommendation.replan with dry_run to preview plans)")
            try:
                switched = switch_primary_goal(self.store, student_id, new_profile_ref, new_goal_id, td, when)
            except GoalSwitchError as e:
                raise RecServiceError("GOAL_SWITCH_REJECTED", str(e)) from e
        # only the goal is written: planning the courses and the week is a later step, run on the student's say
        return {"student_id": student_id, "goal_id": new_goal_id, "profile_ref": new_profile_ref, "goal_set": True,
                "plan_stale": True, "deadline_changed": not switched, "target_date": td.isoformat()}

    def record_evidence(self, student_id: str, skills: Optional[dict[str, dict[str, Any]]] = None,
                        topics: Optional[dict[str, dict[str, Any]]] = None,
                        evidence: Optional[list[dict[str, Any]]] = None, now: Optional[str] = None,
                        replan: bool = True, source: str = "external") -> dict[str, Any]:
        """Merge mastery updates (e.g. from the assessment agent) and replan with evidence.recorded.

        skills: {skill_id: {p_mastery?, level_estimate?, has_theory?, has_practice?}}
        topics: {topic_id: {p_mastery?, recent_fail?, in_progress?}}
        evidence: [{evidence_id, skill_id?, topic_id?, correct, total}]
        """
        kb = self.store.load_kb()
        known_skills = {s.id: s for s in kb.competency.skills}
        known_topics = {t.id for t in kb.competency.topics}
        skills, topics, evidence = skills or {}, topics or {}, evidence or []
        def unknown(kind: str, ids: list[str], known) -> None:
            if ids:
                import difflib
                hints = {i: difflib.get_close_matches(i.lower(), [k.lower() for k in known], n=2, cutoff=0.4)
                         for i in ids}
                raise RecServiceError("UNKNOWN_ID", f"{kind} not in the KB: {ids}; closest valid ids: {hints}. "
                                                    "Use recommendation.catalogue for the full list.")

        unknown("skills", [k for k in skills if k not in known_skills], known_skills)
        unknown("topics", [k for k in topics if k not in known_topics], known_topics)
        # validate every evidence row before writing anything (a bad row must fail loudly, never be skipped)
        unknown("evidence skill_id", [e["skill_id"] for e in evidence if e.get("skill_id")
                                      and e["skill_id"] not in known_skills], known_skills)
        unknown("evidence topic_id", [e["topic_id"] for e in evidence if e.get("topic_id")
                                      and e["topic_id"] not in known_topics], known_topics)
        for e in evidence:
            if not (e.get("skill_id") or e.get("topic_id")):
                raise RecServiceError("INVALID_REQUEST", "each evidence row needs a skill_id or topic_id")
            c, t = int(e.get("correct", 0)), int(e.get("total", 0))
            if t <= 0 or not 0 <= c <= t:
                raise RecServiceError("INVALID_REQUEST", f"evidence needs 0 <= correct <= total and total > 0, "
                                                         f"got {c}/{t}")
        # callers that still send the old 0-4 level: it is p_mastery x levels
        skills = {k: ({**{f: x for f, x in v.items() if f != "level_estimate"},
                       **({"p_mastery": float(v["level_estimate"]) / known_skills[k].levels}
                          if "level_estimate" in v and "p_mastery" not in v else {})})
                  for k, v in skills.items()}
        for k, v in skills.items():
            if "p_mastery" in v and not 0 <= float(v["p_mastery"]) <= 1:
                raise RecServiceError("INVALID_REQUEST", f"skills.{k}.p_mastery must be in [0, 1]")
        when = parse_now(now)
        with self._lock(student_id):
            try:  # the stored document, without the tested-mastery overlay: that is never written back (D36)
                st = self.store.load_inputs(student_id)
            except FileNotFoundError as e:
                raise RecServiceError("NOT_FOUND", str(e)) from e
            m: Mastery = st.mastery
            from .shrinkage import shrink
            for k, v in skills.items():
                cur = (m.skills.get(k) or SkillMastery()).model_dump()
                n_new = sum(int(e.get("total", 0)) for e in evidence if e.get("skill_id") == k)
                if "p_mastery" in v and n_new > 0 and m.skills.get(k) is not None:
                    # a few answers move the estimate part of the way (RC5): 1/10 had sent 0.5 to 0.05
                    prior_p = cur.get("p_mastery")
                    n_all = n_new + sum(e.total for e in m.evidence if e.skill_id == k and e.invalid_at is None)
                    v = {**v, "p_mastery": shrink(float(v["p_mastery"]), prior_p, n_new, n_total=n_all)}
                # an estimate from evidence replaces an onboarding self-report prior: its marker goes (D41), so the
                # assessment engine weighs the entry as an estimate again. Only a real estimate does that: the bridge
                # sends only has_practice (D36, the tested value is the assessment engine's BKT, never copied here),
                # and the stored p_mastery is then still the self-report, so it must stay marked as one.
                if "p_mastery" in v:
                    cur.pop("basis", None)
                    cur.pop("virtual_answers", None)
                cur.update({f: v[f] for f in SkillMastery.model_fields if f in v})
                m.skills[k] = SkillMastery.model_validate(cur)
            for k, v in topics.items():
                cur = m.topics.get(k) or TopicMastery()
                m.topics[k] = cur.model_copy(update={f: v[f] for f in TopicMastery.model_fields if f in v})
            existing = {e.evidence_id for e in m.evidence}
            added = 0
            for e in evidence:
                eid = str(e.get("evidence_id") or "")
                if not eid:  # caller gave no id: a deterministic one keeps re-sends idempotent
                    import hashlib
                    key = f"{student_id}|{source}|{e.get('skill_id')}|{e.get('topic_id')}|{e.get('correct')}|" \
                          f"{e.get('total')}|{when.isoformat()}"
                    eid = f"{source}:{hashlib.sha1(key.encode()).hexdigest()[:12]}"
                if eid in existing:
                    continue  # idempotent: re-sending the same evidence is a no-op
                m.evidence.append(Evidence(evidence_id=eid, skill_id=e.get("skill_id"), topic_id=e.get("topic_id"),
                                           correct=int(e.get("correct", 0)), total=int(e.get("total", 0)),
                                           recorded_at=when, valid_from=when))
                existing.add(eid)
                added += 1
            capped = self._cap_by_evidence(m, skills, known_skills)
            self.store.save_mastery(student_id, m)
            out: dict[str, Any] = {"student_id": student_id, "source": source, "skills_updated": sorted(skills),
                                   "topics_updated": sorted(topics), "evidence_added": added}
            if capped:
                out["capped"] = capped
            if replan:
                out["replan"] = result_to_dict(self.orch.handle(student_id, "evidence.recorded", when, commit=True))
        return out

    def _grade_evidence(self, student_id: str, completed: list[dict[str, Any]], backlogs: list[dict[str, Any]],
                        when: datetime) -> list[dict[str, Any]]:
        """Each passed course sets the starting mastery of the skills it teaches (RC5: an A in ESC111 left
        programming at p 0.16). A skill's prior is the mean of its courses' grade values (``grade_p``); a completed
        course with no grade counts at ``default_grade``, marked ``assumed``. A corrected grade replaces the old row
        (bi-temporal). A skill the student has been quizzed on keeps its quizzed value: only questions move it then.
        The stored document is updated, never the tested-mastery overlay (D36)."""
        cfg = grade_evidence_settings()
        gp = {str(k).upper(): float(v) for k, v in (cfg.get("grade_p") or {}).items()}
        dflt = str(cfg.get("default_grade", "")).upper()
        rows = [(c["code"], str(c.get("grade") or "").strip().upper() or dflt, str(c.get("term", "")),
                 not str(c.get("grade") or "").strip()) for c in completed] + \
               [(b["code"], "F", str(b.get("failed_term", "")), False) for b in backlogs]
        if not cfg.get("enabled", True) or not rows or not gp:
            return []
        g = self.orch.engine.graph
        extra = cfg.get("extra_course_skills") or {}
        known = set(g.skills) if hasattr(g, "skills") else set()
        m: Mastery = self.store.load_inputs(student_id).mastery
        items, out = int(cfg.get("items", 10)), []
        for code, grade, term, assumed in rows:
            if grade not in gp:
                continue  # an unknown grade is no evidence
            for sk in sorted(set(g.course_skills(code)) or set(extra.get(code) or [])):
                if known and sk not in known:
                    continue
                pre = f"grade:{code}:{term}:{sk}"
                eid = f"{pre}:{grade}"
                old_rows = [e for e in m.evidence if e.evidence_id.startswith(pre) and e.invalid_at is None]
                if any(e.evidence_id == eid for e in old_rows):
                    continue  # the same result sent again changes nothing
                for e in old_rows:
                    e.invalid_at = when
                m.evidence.append(Evidence(evidence_id=eid, skill_id=sk, correct=round(gp[grade] * items),
                                           total=items, recorded_at=when, valid_from=when, source_type="institute",
                                           evidence_strength="assumed" if assumed else "graded"))
                cur = m.skills.get(sk) or SkillMastery()
                if cur.has_practice:
                    continue
                mine = [e for e in m.evidence if e.skill_id == sk and e.evidence_id.startswith("grade:")
                        and e.invalid_at is None]
                new = round(sum(e.correct for e in mine) / sum(e.total for e in mine), 4)
                m.skills[sk] = cur.model_copy(update={"p_mastery": new, "has_theory": True})
                out.append({"course": code, "grade": grade, "skill": sk, "p_before": cur.p_mastery, "p_after": new})
        if out or any(e.invalid_at == when for e in m.evidence):
            self.store.save_mastery(student_id, m)
        return out

    @staticmethod
    def _cap_by_evidence(m: Mastery, skills: dict[str, dict[str, Any]], known_skills: dict[str, Any]
                         ) -> dict[str, dict[str, Any]]:
        """A p_mastery sent in this call is capped while few answered items back the skill (D65, CHE_SDE_Y1 N8:
        0.99 from 16 items was accepted). Only values this call set are touched; the evidence rows count, all of
        them still valid, including this call's."""
        cfg = evidence_cap_settings()
        if not cfg.get("enabled", True):
            return {}
        cap, need = float(cfg.get("cap", 0.8)), int(cfg.get("min_items", 20))
        out: dict[str, dict[str, Any]] = {}
        for k, v in skills.items():
            if "p_mastery" not in v:
                continue
            n = sum(e.total for e in m.evidence if e.skill_id == k and e.invalid_at is None)
            sm = m.skills.get(k)
            if sm is None or n >= need:
                continue
            new_p = min(sm.p_mastery, cap)
            if new_p != sm.p_mastery:
                out[k] = {"items": n, "p_mastery": [sm.p_mastery, new_p]}
                m.skills[k] = sm.model_copy(update={"p_mastery": new_p})
        return out

    def update_preferences(self, student_id: str, patch: dict[str, Any], reject_items: Optional[list[str]] = None,
                           unreject_items: Optional[list[str]] = None, completed_items: Optional[list[str]] = None,
                           now: Optional[str] = None, replan: bool = True) -> dict[str, Any]:
        unknown = set(patch or {}) - PREFERENCE_FIELDS
        if unknown:
            raise RecServiceError("INVALID_REQUEST", f"unknown preference fields {sorted(unknown)}; "
                                                     f"allowed: {sorted(PREFERENCE_FIELDS)}")
        when = parse_now(now)
        with self._lock(student_id):
            st = self._student(student_id)
            prefs: Preferences = st.preferences
            data = prefs.model_dump()
            data.update(patch or {})
            if "study_windows" in (patch or {}):
                data["study_windows"] = [StudyWindow.model_validate(w).model_dump() for w in patch["study_windows"]]
                if "hours_per_week" not in patch:  # the free slots are the study hours: one source, set when they are saved
                    data["hours_per_week"] = _window_hours(data["study_windows"])
            data["rejected_items"] = sorted((set(data["rejected_items"]) | set(reject_items or []))
                                            - set(unreject_items or []))
            data["completed_items"] = sorted(set(data["completed_items"]) | set(completed_items or []))
            try:
                new = Preferences.model_validate(data)
            except Exception as e:
                raise RecServiceError("INVALID_REQUEST", f"invalid preferences: {e}") from e
            self.store.save_preferences(student_id, new)
            if self.preferences_sink is not None:
                self.preferences_sink(student_id, new)
            out: dict[str, Any] = {"student_id": student_id, "preferences": new.model_dump(mode="json")}
            if replan:
                out["replan"] = result_to_dict(self.orch.handle(student_id, "preferences.changed", when, commit=True))
        return out

    # ------------------------------------------------------------------ study material
    def list_materials(self, student_id: str, topic_id: str) -> dict[str, Any]:
        """The study material for a block's topic, best first for this student (materials.ranked, the ranking the
        scheduler's own material uses): the one a block shows, then the others it can be swapped for."""
        from .materials import ranked
        st = self._student(student_id)
        graph = self.orch.engine.graph
        if topic_id not in graph.topics:
            raise RecServiceError("NOT_FOUND", f"no topic {topic_id!r}")
        brief = lambda r: {"ref_id": r.id, "title": r.title, "format": r.format, "minutes": r.duration_min,
                           "provider": r.provider}  # noqa: E731
        found = [brief(r) for r in ranked(graph, st.preferences, [topic_id])]
        return {"student_id": student_id, "topic_id": topic_id, "current": found[0] if found else None,
                "alternatives": found[1:9]}

    def swap_material(self, student_id: str, topic_id: str, to_ref_id: str) -> dict[str, Any]:
        """Show ``to_ref_id`` as the topic's material from now on. Only a material of that topic is accepted. The week
        is not rebuilt: the block, its time and its topic stay."""
        if to_ref_id not in {m["ref_id"] for m in self.list_materials(student_id, topic_id)["alternatives"]}:
            raise RecServiceError("INVALID_REQUEST", f"{to_ref_id!r} is not another material for {topic_id!r}; "
                                                     "list the materials first")
        graph = self.orch.engine.graph
        with self._lock(student_id):
            prefs: Preferences = self._student(student_id).preferences
            keep = [r for r in prefs.preferred_items
                    if r not in graph.resources or topic_id not in {c.topic_id for c in graph.resources[r].covers}]
            new = prefs.model_copy(update={"preferred_items": sorted(keep + [to_ref_id])})
            self.store.save_preferences(student_id, new)
            if self.preferences_sink is not None:
                self.preferences_sink(student_id, new)
        return {"student_id": student_id, "topic_id": topic_id, "material": to_ref_id}

    # ------------------------------------------------------------------ academic record
    def update_record(self, student_id: str, completed: Optional[list[dict[str, Any]]] = None,
                      backlogs: Optional[list[dict[str, Any]]] = None, clear_backlogs: Optional[list[str]] = None,
                      current_courses: Optional[list[str]] = None, cpi: Optional[float] = None,
                      now: Optional[str] = None, replan: bool = True, close_term: bool = False,
                      dry_run: bool = False, student_change: bool = False) -> dict[str, Any]:
        """Record results from the academic office: passed courses {code, grade, term}, failed courses
        {code, failed_term} (become backlogs), backlogs cleared, registrations, the new CPI; then replan with
        profile.changed. Every course code must exist in the KB; a passed course clears its backlog.

        close_term=true is the end-of-term roll-over: every current registration needs a result, the term must
        be within 30 days of its end, and the profile moves to the next term (and year, after an EVEN term) with
        ``current_courses`` set to the next term's registrations (default none yet). Without it, a result for a
        course the student is still registered in is refused: the term has not ended, so it cannot be graded.

        dry_run=true saves nothing: it returns the profile as it would be and the replan it would cause (plan,
        validation and PlanDiff), so a course add or drop can be shown before the student confirms it; with
        replan=false it saves and replans nothing.

        student_change=true marks ``current_courses`` as the student's own add or drop: it is checked against the
        registration rules (registration.py) and refused if one fails. A dry run returns the problems instead."""
        kb = self.orch.engine.graph.courses

        def spelled(rows):  # a code the KB lacks is read as its other spelling there (D115)
            if rows is None:
                return None
            return [{**x, "code": resolve_code(x.get("code"), kb)} if isinstance(x, dict) else resolve_code(x, kb)
                    for x in rows]
        completed, backlogs = spelled(completed), spelled(backlogs)
        clear_backlogs, current_courses = spelled(clear_backlogs), spelled(current_courses)
        codes = [c.get("code") for c in (completed or [])] + [b.get("code") for b in (backlogs or [])] \
            + list(clear_backlogs or []) + list(current_courses or [])
        unknown = sorted({c for c in codes if c not in kb})
        if unknown:
            raise RecServiceError("UNKNOWN_ID", f"unknown course codes {unknown}")
        if cpi is not None and not 0 <= float(cpi) <= 10:
            raise RecServiceError("INVALID_REQUEST", "cpi must be between 0 and 10")
        if not any(x is not None for x in (completed, backlogs, clear_backlogs, current_courses, cpi)) \
                and not close_term:
            raise RecServiceError("INVALID_REQUEST", "nothing to update")
        when = parse_now(now)
        with self._lock(student_id):
            st = self._student(student_id)
            if current_courses is not None and not close_term:
                # registrations given after the stored term is over are the next term's (get_record shows that
                # term): roll the stored one first, as the planner does, so they don't replace its courses
                from .terms import planning_profile
                st.profile = planning_profile(st.profile, when.date())
            prof = st.profile.model_dump(mode="json")
            graded = [c["code"] for c in completed or []] + [b["code"] for b in backlogs or []]
            registered = set(prof["current_courses"])
            term = prof["current_term"]
            registration = None
            if student_change and current_courses is not None and not close_term:
                registration = self._registration_check(st, list(current_courses))
                if registration["problems"] and not dry_run:
                    raise RecServiceError("INVALID_REQUEST", " ".join(p["message"] for p in registration["problems"]))
            if close_term:
                from .terms import term_end_date
                missing = sorted(registered - set(graded))
                if missing:
                    raise RecServiceError("INVALID_REQUEST", f"closing {term} needs a result for every current "
                                                             f"registration; missing {missing}")
                end = term_end_date(term)
                if (end - when.date()).days > 30:
                    raise RecServiceError("INVALID_REQUEST", f"{term} runs until {end.isoformat()}; it can be "
                                                             f"closed from 30 days before its end")
            else:
                live = sorted(registered & set(graded))
                if live:
                    raise RecServiceError("INVALID_REQUEST", f"{live} registered in the current term {term}: their "
                                                             f"results come at term end, so record them then with "
                                                             f"close_term=true (to drop a course, update "
                                                             f"current_courses instead)")
            done = {c["code"]: c for c in prof["completed_courses"]}
            for c in completed or []:
                done[c["code"]] = {"code": c["code"], "grade": str(c.get("grade", "")), "term": str(c.get("term", ""))}
                if c.get("evidence_strength") == "self_declared":  # typed by the student, not graded
                    done[c["code"]]["evidence_strength"] = "self_declared"
            bl = {b["code"]: b for b in prof["backlogs"]}
            for b in backlogs or []:
                if b["code"] in done:
                    raise RecServiceError("INVALID_REQUEST", f"{b['code']} is recorded as passed; not a backlog")
                bl[b["code"]] = {"code": b["code"], "failed_term": str(b.get("failed_term", ""))}
            for code in list(clear_backlogs or []) + [c["code"] for c in completed or []]:
                bl.pop(code, None)
            # newly passed courses use up the remaining credits of their slot type
            before = {c.code for c in st.profile.completed_courses}
            for c in completed or []:
                course = kb[c["code"]]
                if c["code"] not in before and course.type in prof["remaining_slot_credits"]:
                    prof["remaining_slot_credits"][course.type] = max(
                        0, prof["remaining_slot_credits"][course.type] - course.credits)
            prof["completed_courses"] = sorted(done.values(), key=lambda c: (c.get("term", ""), c["code"]))
            prof["backlogs"] = sorted(bl.values(), key=lambda b: b["code"])
            if current_courses is not None:
                prof["current_courses"] = list(current_courses)
            if cpi is not None:
                prof["cpi"] = float(cpi)
            rolled = None
            if close_term:
                from .terms import next_term, term_kind
                nxt = next_term(term)
                prof["current_term"] = nxt
                if term_kind(nxt) == "ODD":
                    prof["current_year"] = int(prof["current_year"]) + 1
                # the courses the student confirmed for the new term are its registrations unless the office says
                confirmed = [c.code for c in (st.skill_set.confirmed_courses if st.skill_set else []) if c.term == nxt]
                prof["current_courses"] = list(current_courses if current_courses is not None else confirmed)
                if prof.get("terms_remaining"):
                    prof["terms_remaining"] = max(1, int(prof["terms_remaining"]) - 1)
                rolled = {"closed": term, "now": nxt, "year": prof["current_year"]}
            from .models import Profile
            if dry_run:
                preview: dict[str, Any] = {"student_id": student_id, "profile": prof, "dry_run": True}
                if registration is not None:
                    preview["registration"] = registration
                if replan and not (registration and registration["problems"]):
                    res = self.orch.handle(student_id, "profile.changed", when, commit=False,
                                           profile=Profile.model_validate(prof))
                    preview["replan"] = result_to_dict(res)
                return preview
            self.store.save_profile(student_id, Profile.model_validate(prof))
            graded_ev = self._grade_evidence(student_id, completed or [], backlogs or [], when)
            out: dict[str, Any] = {"student_id": student_id, "profile": prof}
            if graded_ev:
                out["grade_evidence"] = graded_ev
            if rolled:
                out["term_rollover"] = rolled
            if replan:
                out["replan"] = result_to_dict(self.orch.handle(student_id, "profile.changed", when, commit=True))
        return out

    # ------------------------------------------------------------------ skill set
    def confirm_courses(self, student_id: str, courses: list[dict[str, Any]], now: Optional[str] = None,
                        replan: bool = True) -> dict[str, Any]:
        """The student confirms they have taken up courses [{code, term}] for a later term. Every skill of each
        course joins their skill set dated to that term (bundled skills no goal asked for included, D112), then
        replans with skill_set.changed. Confirming again for the same term is a no-op; a new term replaces it."""
        from .models import ConfirmedCourse, SkillSet
        from .terms import parse_term, term_key
        kb = self.orch.engine.graph.courses
        unknown = sorted({c.get("code") for c in courses if c.get("code") not in kb})
        if unknown:
            raise RecServiceError("UNKNOWN_ID", f"unknown course codes {unknown}")
        when = parse_now(now)
        self._need(student_id, "goal")
        with self._lock(student_id):
            st = self._student(student_id)
            current = term_key(st.profile.current_term)
            for c in courses:
                try:
                    parse_term(str(c.get("term", "")))
                except ValueError:
                    raise RecServiceError("INVALID_REQUEST", f"bad term {c.get('term')!r}; use e.g. 2027-ODD")
                if term_key(c["term"]) <= current:
                    raise RecServiceError("INVALID_REQUEST", f"{c['code']}: {c['term']} is not after the current "
                                                             f"term {st.profile.current_term}; this term's courses "
                                                             f"are registrations (update_record)")
            doc = st.skill_set or SkillSet(student_id=student_id)
            held = {c.code: c for c in doc.confirmed_courses}
            for c in courses:
                if held.get(c["code"]) is None or held[c["code"]].term != c["term"]:
                    held[c["code"]] = ConfirmedCourse(code=c["code"], term=c["term"], confirmed_at=when)
            doc = SkillSet(student_id=student_id, confirmed_courses=sorted(held.values(), key=lambda c: (c.term, c.code)))
            self.store.save_skill_set(student_id, doc)
            out: dict[str, Any] = {"student_id": student_id, "skill_set": doc.model_dump(mode="json"),
                                   "skills_added": {c["code"]: sorted(self.orch.engine.graph.course_skills(c["code"]))
                                                    for c in courses}}
            if replan:
                out["replan"] = result_to_dict(self.orch.handle(student_id, "skill_set.changed", when, commit=True))
        return out

    def _registration_check(self, st, proposed: list[str]) -> dict[str, Any]:
        plan = st.plans.current()
        planned = [c.code for t in (plan.semester_plan.terms if plan else [])
                   if t.term == st.profile.current_term for c in t.courses]
        before = list(st.profile.current_courses) or planned
        problems, warnings = check_registration(self.orch.engine.graph, self._rulebook().parameters, st.profile,
                                                proposed, before)
        return {"before": before, "problems": problems, "warnings": warnings}

    # ------------------------------------------------------------------ exam prep and short-term goals
    def add_short_goal(self, student_id: str, goal_id: str, skills: Optional[list[dict[str, Any]]] = None,
                       target_date: Optional[str] = None, now: Optional[str] = None, replan: bool = True,
                       course_code: Optional[str] = None, tags: Optional[list[str]] = None) -> dict[str, Any]:
        """A short-term goal: a bucket of skills and a deadline; its topics are planned at their prep_hours until it
        is closed. Exam prep is this goal and nothing else (D186): the bucket is the skills the student picked
        ({skill_id, target_level}), or a course's skills (course_code), or the requirements of the student's goals
        that share a tag (tags); the deadline is the exam date. Adding the same goal_id again updates it."""
        from datetime import date as _date
        from .models import GoalInstance, GoalRequirement
        g = self.orch.engine.graph
        st0 = self._student(student_id)
        picked = {k["skill_id"]: k.get("target_level") for k in skills or []}
        if course_code:
            if course_code not in g.courses:
                raise RecServiceError("UNKNOWN_ID", f"unknown course code {course_code!r}")
            picked.update({k: t.target_level for k, t in g.course_skills(course_code).items()})
        for x in st0.goals.current() if tags else []:
            gp = g.goal_profiles.get(x.profile_ref)
            if gp and set(tags) & set(gp.tags):
                picked.update({r.skill_id: r.target_level for r in gp.requirements})
        unknown = sorted(set(picked) - set(g.skills))
        if not picked or unknown:
            raise RecServiceError("UNKNOWN_ID" if unknown else "INVALID_REQUEST",
                                  f"unknown skills {unknown}" if unknown else "a short-term goal needs skills")
        when = parse_now(now)
        try:
            due = _date.fromisoformat(target_date)
        except (TypeError, ValueError):
            raise RecServiceError("INVALID_REQUEST", "a short-term goal needs a target_date (YYYY-MM-DD)")
        if due < when.date():
            raise RecServiceError("INVALID_REQUEST", f"target_date {due} is in the past")
        goal = GoalInstance(
            goal_id=goal_id, profile_ref=f"custom:{goal_id}", target_date=due, horizon="short", valid_from=when,
            skills=[GoalRequirement(skill_id=k, target_level=float(
                lvl if lvl is not None else max((t.target_level for _, t in g.topics_by_skill.get(k, [])), default=1.0)))
                for k, lvl in picked.items()],
            course_code=course_code if course_code and not skills and not tags else None)
        with self._lock(student_id):
            st = self._student(student_id)
            if any(x.goal_id == goal_id and x.horizon == "long" for x in st.goals.active_goals):
                raise RecServiceError("INVALID_REQUEST", f"goal_id {goal_id!r} already exists")
            st.goals.active_goals = [x for x in st.goals.active_goals if x.goal_id != goal_id] + [goal]
            self.store.save_goals(student_id, st.goals)
            out: dict[str, Any] = {"student_id": student_id, "goal_id": goal_id, "course_code": goal.course_code,
                                   "target_date": due.isoformat()}
            if replan:
                # exam prep changes the week only: the course plan is re-solved on Plan my courses or a goal switch,
                # never as a side effect of a quiz (it used to run goal.changed, and the reply listed course changes)
                res = self.orch.handle(student_id, "schedule.requested", when, commit=True)
                out["replan"] = result_to_dict(res)
                items = (res.plan.weekly_plan.items if res.plan and res.plan.weekly_plan else [])
                mine = sorted((i for i in items if getattr(i.reason_trace, "goal_id", None) == goal_id),
                              key=lambda i: i.scheduled_time)
                out["prep"] = {"blocks": len(mine), "minutes": sum(i.minutes for i in mine),
                               "first": mine[0].scheduled_time.isoformat() if mine else None}
        return out

    # ------------------------------------------------------------------ pins
    def set_pins(self, student_id: str, pins: list[dict[str, Any]], now: Optional[str] = None,
                 replan: bool = True) -> dict[str, Any]:
        """Replace the student's course pins [{code, term}] (the courses they locked into a term) and replan with
        profile.changed. The semester solver places each pin as a hard choice; pins it cannot hold are listed
        in the result's ``unplaced_pins`` with a reason."""
        import re as _re
        kb = self.orch.engine.graph.courses
        clean, seen = [], set()
        for p in pins or []:
            code, term = str(p.get("code", "")), str(p.get("term", ""))
            if code not in kb:
                raise RecServiceError("UNKNOWN_ID", f"unknown course code {code!r}")
            if not _re.fullmatch(r"\d{4}-(EVEN|ODD)", term):
                raise RecServiceError("INVALID_REQUEST", f"term must look like 2027-ODD, got {term!r}")
            if code in seen:
                raise RecServiceError("INVALID_REQUEST", f"{code} is pinned twice")
            seen.add(code)
            clean.append({"code": code, "term": term})
        self._need(student_id, "goal")
        with self._lock(student_id):
            st = self._student(student_id)
            prof = st.profile.model_dump(mode="json")
            prof["pinned_courses"] = clean
            from .models import Profile
            self.store.save_profile(student_id, Profile.model_validate(prof))
            out: dict[str, Any] = {"student_id": student_id, "pins": clean}
            if replan:
                r = result_to_dict(self.orch.handle(student_id, "profile.changed", parse_now(now), commit=True),
                                   include_plan=False)
                plan = self.store.load_student(student_id).plans.current()
                out["replan"] = r
                out["unplaced_pins"] = plan.semester_plan.unplaced_pins if plan else []
        return out

    # ------------------------------------------------------------------ UG rulebook
    def _rulebook(self):
        return cached_rulebook()

    def get_rulebook(self, rule_id: Optional[str] = None, status: Optional[str] = None) -> dict[str, Any]:
        """The compiled UG rulebook: lint report, parameters, and each rule (text, formula, hard/soft, weight,
        section, status, data it needs). rule_id returns one rule; status filters (COMPILED, UNFORMALIZED...)."""
        rb = self._rulebook()
        cfg = self.orch.engine.graph.rules.rulebook
        rules = [r.summary() for r in rb.rules if (rule_id is None or r.id == rule_id)
                 and (status is None or r.status == status.upper())]
        if rule_id and not rules:
            raise RecServiceError("NOT_FOUND", f"no rule {rule_id!r}")
        return {"lint": rb.lint_report(), "parameters": rb.parameters, "durations": rb.durations,
                "kb_config": cfg.model_dump(), "rules": rules}

    @staticmethod
    def _apply_edits(sp: SemesterPlan, edits: list[dict[str, Any]], graph,
                     programme_id: Optional[str] = None) -> SemesterPlan:
        """Hypothetical plan: edits are {op: add | remove | move, code, term} (open courses by resource id)."""
        sp = sp.model_copy(deep=True)
        by_term = {t.term: t for t in sp.terms}

        def remove(code: str) -> Optional[Any]:
            for t in sp.terms:
                for lst in (t.courses, t.open_courses):
                    for x in list(lst):
                        if getattr(x, "code", None) == code or getattr(x, "resource_id", None) == code:
                            lst.remove(x)
                            return x
            return None

        for e in edits or []:
            op, code, term = e.get("op"), str(e.get("code", "")), e.get("term")
            if op not in ("add", "remove", "move") or not code or (op != "remove" and not term):
                raise RecServiceError("INVALID_REQUEST", f"bad edit {e!r}; expected {{op: add|remove|move, code, "
                                                         f"term}}")
            old = remove(code)
            if op == "remove":
                continue
            if term not in by_term:
                by_term[term] = TermPlan(term=term, total_credits=0)
                sp.terms.append(by_term[term])
                sp.terms.sort(key=lambda t: term_key(t.term))
            if isinstance(old, OpenCourse):
                by_term[term].open_courses.append(old)
            elif isinstance(old, SemesterCourse):
                by_term[term].courses.append(old)
            elif code in graph.courses:
                by_term[term].courses.append(SemesterCourse(code=code, slot=effective_course_type(
                    graph.courses[code], programme_id), stream="PINNED",
                                                            why="hypothetical edit",
                                                            credits=graph.courses[code].credits))
            elif code in graph.resources:
                by_term[term].open_courses.append(OpenCourse(resource_id=code, stream="PINNED",
                                                             credits=graph.resources[code].credits))
            else:
                raise RecServiceError("NOT_FOUND", f"unknown course or resource {code!r}")
        for t in sp.terms:
            t.total_credits = sum(c.credits for c in t.courses) + sum(o.credits for o in t.open_courses)
        return sp

    def check_plan_rules(self, student_id: str, version: Optional[int] = None,
                         edits: Optional[list[dict[str, Any]]] = None, rule_ids: Optional[list[str]] = None,
                         include_passed: bool = False) -> dict[str, Any]:
        """Verify the current (or a given) plan, optionally with hypothetical edits, against the UG rulebook.
        Read-only: nothing is written. Returns feasibility, every violation with its witness, citation and
        repair, soft penalty and the rules the data could not judge."""
        st = self._student(student_id)
        plan = (st.plans.current() if version is None
                else next((p for p in st.plans.plans if p.plan_version == version), None))
        if plan is None:
            raise RecServiceError("NOT_FOUND", f"no plan for {student_id}; call recommendation.replan first")
        graph = self.orch.engine.graph
        sp = self._apply_edits(plan.semester_plan, edits or [], graph, st.profile.programme_id)
        rep = check_plan(graph, st.profile, sp, st.preferences, only=set(rule_ids) if rule_ids else None)
        d = rep.to_dict()
        if not include_passed:
            d["results"] = [r for r in d["results"] if r["outcome"] not in ("PASS",)]
        return {"student_id": student_id, "plan_version": plan.plan_version, "edits": edits or [], **d}

    def set_rule_settings(self, student_id: str, rules: dict[str, dict[str, Any]], now: Optional[str] = None,
                          replan: bool = True) -> dict[str, Any]:
        """Flexibility sliders: {rule_id: {weight: 0-100, treat_as_hard: bool}} for SOFT rules only, merged into
        the student's preferences. Hard rules are refused (they need an SUGC waiver). weight=null resets."""
        rb = self._rulebook()
        with self._lock(student_id):
            st = self._student(student_id)
            current = parse_settings((st.preferences.model_extra or {}).get("rule_settings"))
            merged = current.model_dump()
            for rid, v in (rules or {}).items():
                if v is None:
                    merged["rules"].pop(rid, None)
                else:
                    merged["rules"][rid] = {**merged["rules"].get(rid, {}), **v}
            try:
                new = parse_settings(merged)
            except Exception as e:
                raise RecServiceError("INVALID_REQUEST", f"invalid rule settings: {e}") from e
            errors = validate_settings(new, rb)
            if errors:
                raise RecServiceError("INVALID_REQUEST", "; ".join(errors))
            data = st.preferences.model_dump()
            data["rule_settings"] = new.model_dump(exclude_none=True)
            self.store.save_preferences(student_id, Preferences.model_validate(data))
            out: dict[str, Any] = {"student_id": student_id, "rule_settings": data["rule_settings"]}
            if replan:
                out["replan"] = result_to_dict(self.orch.handle(student_id, "profile.changed", parse_now(now),
                                                                commit=True), include_plan=False)
        return out

    def record_rule_waiver(self, student_id: str, waiver: dict[str, Any], now: Optional[str] = None,
                           replan: bool = True) -> dict[str, Any]:
        """Record an SUGC waiver (rule_id, reference, granted_by, date, optional course / term) on the academic
        record. Only rules the manual marks waivable_by_sugc are accepted. This records a decision already
        taken by the institute; it is not a way for a student to relax a rule."""
        rb = self._rulebook()
        try:
            w = Waiver.model_validate(waiver)
        except Exception as e:
            raise RecServiceError("INVALID_REQUEST", f"invalid waiver: {e}") from e
        errors = validate_waivers([w], rb)
        if errors:
            raise RecServiceError("INVALID_REQUEST", "; ".join(errors))
        with self._lock(student_id):
            st = self._student(student_id)
            prof = st.profile.model_dump(mode="json")
            existing = [x.model_dump() for x in parse_waivers(prof.get("rule_waivers"))]
            existing = [x for x in existing if not (x["rule_id"] == w.rule_id and x["reference"] == w.reference)]
            prof["rule_waivers"] = existing + [w.model_dump()]
            from .models import Profile
            self.store.save_profile(student_id, Profile.model_validate(prof))
            out: dict[str, Any] = {"student_id": student_id, "rule_waivers": prof["rule_waivers"]}
            if replan:
                out["replan"] = result_to_dict(self.orch.handle(student_id, "profile.changed", parse_now(now),
                                                                commit=True), include_plan=False)
        return out

    # ------------------------------------------------------------------ catalogue
    def catalogue(self, what: str = "goals") -> dict[str, Any]:
        kb = self.store.load_kb()
        if what == "goals":
            return {"goals": [{"id": g.id, "name": g.name, "tags": g.tags,
                               "requirements": [r.model_dump() for r in g.requirements]}
                              for g in kb.competency.goal_profiles]}
        if what == "skills":
            return {"skills": [s.model_dump() for s in kb.competency.skills]}
        if what == "courses":
            return {"courses": [{"code": c.code, "title": c.title, "credits": c.credits, "type": c.type,
                                 "offered_in": c.offered_in} for c in kb.structure.courses]}
        if what == "programme":
            # one number only when every programme in the KB agrees: this call names no student
            terms = {p.duration_terms for p in kb.structure.programmes or [kb.structure.programme]}
            return {"duration_terms": terms.pop() if len(terms) == 1 else None}
        if what == "events":
            return {"events": {e: sorted(s) for e, s in EVENT_STAGES.items()}}
        if what == "resources":  # NPTEL lectures and courses by the ids that plans and calendar blocks carry
            found = {x["id"]: x for x in getattr(self.store, "linked_lectures", list)()}
            found.update({x.id: {"id": x.id, "title": x.title, "url": getattr(x, "url", None)}
                          for x in kb.content.resources if getattr(x, "provider", None) == "NPTEL"})
            return {"resources": list(found.values())}
        raise RecServiceError("INVALID_REQUEST", "what must be goals | skills | courses | events | programme | resources")

    def list_students(self) -> dict[str, Any]:
        return {"students": self.store.list_students()}
