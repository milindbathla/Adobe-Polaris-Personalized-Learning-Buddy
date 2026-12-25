"""Bridge: assessment evidence -> recommendation mastery.

Both engines use the same skills now (the recommender's sk_* / nc_* / cs_* ids, D33) and the same student record,
so there is no translation table: an item's skills are recommendation skills. The bridge aggregates tested
attempts into per-skill evidence and sends it through recommendation.record_evidence, which validates ids and
replans with evidence.recorded.

What is sent, deliberately conservatively:
  * evidence: one record per (session, skill) for the item's primary and secondary skill: correct / total over
    engaged attempts (score >= 0.5 = correct). Ids are stable (assess:<student>:<session>:<skill>), so re-pushing
    is idempotent and a later push adds only the new sessions.
  * p_mastery is NOT sent (D36): the assessment engine's BKT P(L) is the one mastery value for a tested skill, and
    the recommender reads it at plan time through ``AssessmentMasterySource`` instead of storing a copy.
  * has_practice = true for any skill with tested evidence, with half_life_days and last_practiced_at so the
    weekly plan can book revision before a dated exam (forgetting; never used for the semester plan).
"""
from __future__ import annotations

from collections import defaultdict
import threading
from contextlib import contextmanager
from typing import Any, Optional

from assessment_agent.service import AssessmentService
from recommendation_system.src.service import RecommendationService


class AssessmentRecommendationBridge:
    def __init__(self, assessment: AssessmentService, recommendation: RecommendationService):
        self.a = assessment
        self.r = recommendation

    def build_payload(self, assessment_student_id: str, session_id: Optional[str] = None, min_attempts: int = 3) -> dict[str, Any]:
        known = {s["id"]: s for s in self.r.catalogue("skills")["skills"]}
        sessions = ([self.a.get_session(assessment_student_id, session_id)] if session_id else
                    [self.a.get_session(assessment_student_id, s["session_id"])
                     for s in self.a.store.list_sessions(assessment_student_id)])
        tally: dict[str, list[int]] = defaultdict(lambda: [0, 0])          # all sessions (for p_mastery gating)
        per_session: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
        unknown: set[str] = set()
        for sess in sessions:
            for att in sess.get("attempts", []):
                if att.get("evidence_weight", 0) <= 0:
                    continue  # rapid guesses carry no evidence
                it = self.a.store.load_item(att["item_id"])
                for rk in it.skill_ids:
                    if rk not in known:
                        unknown.add(rk)  # dropped from the recommender's KB since the item was written
                        continue
                    for t in (tally[rk], per_session[(sess["session_id"], rk)]):
                        t[0] += int(att["score"] >= 0.5)
                        t[1] += 1
        signals = {s["skill"]: s for s in self.a.get_signals(assessment_student_id)["skills"]}
        skills: dict[str, dict[str, Any]] = {}
        for rk in tally:
            sig = signals.get(rk)
            upd: dict[str, Any] = {"has_practice": True}
            if sig and sig.get("last_practiced_at"):  # forgetting, for the weekly plan's revision before exams
                upd.update(half_life_days=sig["half_life_days"], last_practiced_at=sig["last_practiced_at"])
            skills[rk] = upd
        evidence = [{"evidence_id": f"assess:{assessment_student_id}:{sid}:{rk}", "skill_id": rk,
                     "correct": c, "total": n} for (sid, rk), (c, n) in sorted(per_session.items())]
        return {"skills": skills, "evidence": evidence, "unknown_skills": sorted(unknown),
                "sessions_used": [s["session_id"] for s in sessions]}

    def push(self, assessment_student_id: str, recommendation_student_id: Optional[str] = None,
             session_id: Optional[str] = None, now: Optional[str] = None, dry_run: bool = False,
             min_attempts: int = 3) -> dict[str, Any]:
        """``recommendation_student_id`` defaults to the same id: both engines read the shared student record."""
        payload = self.build_payload(assessment_student_id, session_id, min_attempts)
        if dry_run or not payload["evidence"]:
            return {"dry_run": dry_run, "payload": payload,
                    "note": "" if payload["evidence"] else "no engaged attempts on recommendation skills"}
        # one or two answered items record evidence but do not move the plan: with one test a month, a single
        # lucky answer replanned the student (simulation 2026-11-27, C14). Per session when one is named, else all.
        answered = sum(int(e.get("total") or 0) for e in payload["evidence"]
                       if session_id is None or f":{session_id}:" in e["evidence_id"])
        from assessment_agent.config import MIN_ITEMS_FOR_REPLAN
        replan = answered >= MIN_ITEMS_FOR_REPLAN
        res = self.r.record_evidence(recommendation_student_id or assessment_student_id, payload["skills"], None,
                                     payload["evidence"], now, replan=replan,
                                     source=f"assessment:{assessment_student_id}")
        return {"dry_run": False, "payload": payload, "recommendation": res, "replanned": replan,
                **({} if replan else {"note": f"{answered} answered item(s): evidence recorded, no replan below "
                                              f"{MIN_ITEMS_FOR_REPLAN}"})}


def tested_min_attempts() -> int:
    """``mastery.tested_min_attempts`` from config/thresholds.yaml (CLAUDE.md 5)."""
    from pathlib import Path

    try:
        import yaml
        cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "thresholds.yaml")
                             .read_text(encoding="utf-8")) or {}
        return int(((cfg.get("mastery") or {}).get("tested_min_attempts")) or 3)
    except Exception:  # noqa: BLE001
        return 3


class AssessmentMasterySource:
    """The assessment engine as the recommender's mastery for tested skills (D36: one mastery value).

    ``tested(student_id)``: {skill_id: BKT p_mastery} for every skill with at least ``mastery.tested_min_attempts``
    engaged attempts. The recommender overlays these on its stored estimate when it loads a student
    (``storage.with_calendar``), in memory only, so no second copy is ever written. A student the assessment
    engine does not know has no tested skills."""

    def __init__(self, assessment: AssessmentService, min_attempts: Optional[int] = None):
        self.a = assessment
        self.min_attempts = min_attempts if min_attempts is not None else tested_min_attempts()

    def tested(self, student_id: str) -> dict[str, float]:
        try:
            sig = self.a.get_signals(student_id)
        except Exception:  # noqa: BLE001  not registered / no state: nothing tested
            return {}
        return {s["skill"]: round(float(s["p_mastery"]), 4) for s in sig.get("skills", [])
                if int(s.get("n_attempts_total") or 0) >= self.min_attempts}

    def tested_counts(self, student_id: str) -> dict[str, int]:
        """Answered items behind each tested value, for the small-sample shrinkage (RC5)."""
        try:
            sig = self.a.get_signals(student_id)
        except Exception:  # noqa: BLE001
            return {}
        return {s["skill"]: int(s.get("n_attempts_total") or 0) for s in sig.get("skills", [])}


class PlanCalendarBridge:
    """Recommendation weekly plan -> Calendar Object, through the Calendar Agent's SYNC_STUDY_PLAN.

    The calendar agent protects student-pinned blocks, checks HARD conflicts and supersedes the
    planner's older blocks in the window. Event ids follow the recommender's own scheme
    (evt_study_<rec_id>_v<plan_version>) so it can still trace a block the student later edits.
    """

    def __init__(self, recommendation: RecommendationService, calendar: Any):
        self.r = recommendation
        self.c = calendar

    def study_blocks(self, rec_student_id: str, version: Optional[int] = None) -> tuple[list[dict], dict]:
        plan = self.r.get_plan(rec_student_id, version, part="weekly")["plan"]
        return plan_study_blocks(plan)

    def push(self, rec_student_id: str, calendar_student_id: Optional[str] = None, version: Optional[int] = None,
             dry_run: bool = False, window_start: Optional[str] = None) -> dict[str, Any]:
        plan = self.r.get_plan(rec_student_id, version, part="weekly")["plan"]
        return sync_plan(self.c, calendar_student_id or rec_student_id, plan, dry_run=dry_run,
                         window_start=window_start)


def _block_subtype(it: dict[str, Any]) -> str:
    """Calendar subtype of a weekly block (D79). A course practice set is PRACTICE_SET; an open exercise resource
    stays PRACTICE."""
    if it["kind"] == "practice" and str(it["ref_id"]).startswith("pset:"):
        return "PRACTICE_SET"
    return {"media": "MEDIA", "practice": "PRACTICE", "assessment": "ASSESSMENT", "opportunity": "OPPORTUNITY",
            "prep": "PREP", "revision": "REVISION", "goal_resource": "GOAL_RESOURCE",
            "goal_practice": "GOAL_PRACTICE"}.get(it["kind"], it["kind"].upper())


def plan_study_blocks(plan: dict[str, Any]) -> tuple[list[dict], dict]:
    """A plan's weekly items as Calendar Object study blocks (the student's pinned blocks are already there). Only
    the plan's calendar weeks are written: the later weeks, to the goal's deadline, are a provisional outline that
    every replan places again. A plan saved before calendar weeks existed writes its whole (two-week) horizon."""
    from datetime import datetime, timedelta

    from recommendation_system.src.calendar_view import study_block_event_id

    weekly = plan.get("weekly_plan") or {}
    near = weekly.get("calendar_weeks") or weekly.get("horizon_weeks") or []
    blocks = []
    for it in weekly.get("items", []):
        if it.get("pinned"):
            continue  # the student's own block is already in the calendar
        if near and it.get("week") and it["week"] not in near:
            continue  # a provisional week: shown from the plan, not written into the calendar
        start = datetime.fromisoformat(str(it["scheduled_time"]))
        goal = (it.get("reason_trace") or {}).get("goal_id")
        blocks.append({
            "event_id": study_block_event_id(it["rec_id"], plan["plan_version"]),
            "title": it.get("title") or it["ref_id"], "start": start.isoformat(),
            "end": (start + timedelta(minutes=int(it["minutes"]))).isoformat(),
            "subtype": _block_subtype(it),
            "lock": "FLEXIBLE", "plan_version": plan["plan_version"],
            # ref_id / course_code let the app open the block: a practice set (pset:<course>:n), the resource, or
            # the goal resource (D79)
            "links": {"topic_ids": it.get("topic_ids", []), "skill_ids": it.get("skill_ids", []),
                      "goal_ids": [goal] if goal and not goal.startswith(("STREAM_", "EXPLORE:")) else [],
                      "ref_id": it["ref_id"], "kind": it["kind"],
                      **({"course_code": it["ref_id"].split(":", 2)[1]}
                         if str(it["ref_id"]).startswith(("pset:", "rev:")) else {})},
        })
    meta = {"plan_version": plan["plan_version"], "horizon_weeks": near}
    return blocks, meta


def sync_plan(calendar: Any, student_id: str, plan: dict[str, Any], dry_run: bool = False,
              window_start: Optional[str] = None) -> dict[str, Any]:
    """Write a plan's study blocks through the Calendar Agent's SYNC_STUDY_PLAN. The sync window is the plan's
    whole horizon (from the plan's creation to the end of its last week), not just the span of the new blocks:
    older planner blocks anywhere in the horizon are superseded, and a plan with no items clears them instead of
    leaving stale ones behind."""
    from datetime import datetime, timedelta

    blocks, meta = plan_study_blocks(plan)
    weeks = meta.get("horizon_weeks") or []
    start = window_start or plan.get("created_at") or (min(b["start"] for b in blocks) if blocks else None)
    end = None
    if weeks:
        y, w = weeks[-1].split("-W")
        end = (datetime.fromisocalendar(int(y), int(w), 1) + timedelta(days=7)).isoformat()
    elif blocks:
        end = max(b["end"] for b in blocks)
    if start is None or end is None:
        return {"synced": False, "note": "plan has no weekly horizon", **meta}
    if datetime.fromisoformat(str(start)).tzinfo and not datetime.fromisoformat(end).tzinfo:
        end = datetime.fromisoformat(end).replace(tzinfo=datetime.fromisoformat(str(start)).tzinfo).isoformat()
    payload = {"study_blocks": blocks, "dry_run": dry_run, "window_start": str(start), "window_end": end}
    resp = calendar.ask("PLANNER", student_id, "SYNC_STUDY_PLAN", payload)
    return {"synced": not dry_run, "blocks_sent": len(blocks), **meta, "calendar": resp.get("data", resp)}


def planner_calendar(store: Any, student_id: str) -> dict[str, Any]:
    """The student's calendar as the planner sees it: their own events plus the institute-wide ones (mid-sem and
    end-sem exams, breaks; D35). Those live only in kb.academic_event, so the stored file alone left the planner
    scheduling goal study straight through exam weeks."""
    out = store.get_or_load_calendar(student_id).model_dump(mode="json")
    own = {e.get("event_id") for e in out.get("active_events", [])}
    out["active_events"] = out.get("active_events", []) + [
        e.model_dump(mode="json") for e in store.seed_events_for(student_id) if e.event_id not in own]
    return out


class CalendarLink:
    """The Calendar Object as the recommender's calendar without the gateway (D36: one calendar in every mode).
    ``RecommendationService`` attaches one when nothing else set a ``calendar_source``. Same contract as
    ``CalendarObjectSource``: load the student's calendar, commit a plan's study blocks through SYNC_STUDY_PLAN."""

    def __init__(self, calendar: Any):
        self.calendar = calendar  # a CalendarBundle

    def load(self, student_id: str) -> Optional[dict[str, Any]]:
        return planner_calendar(self.calendar.service.store, student_id)

    def commit_plan(self, student_id: str, plan: Any, now: Any) -> dict[str, Any]:
        data = plan.model_dump(mode="json") if hasattr(plan, "model_dump") else plan
        out = sync_plan(self.calendar, student_id, data, window_start=now.isoformat())
        cal = out.pop("calendar", {}) or {}
        return {**out, **{k: cal.get(k) for k in ("created_count", "updated_count", "cancelled_count",
                                                  "preserved_pinned_count", "calendar_version") if k in cal}}


def calendar_prefs_from(p: Any) -> dict[str, Any]:
    """The calendar object's view of the recommender's study preferences: weekly hours, the daily window that
    spans the study windows, and the longest session (= longest item)."""
    out: dict[str, Any] = {}
    if p.hours_per_week is not None:
        out["hours_per_week"] = max(1, int(round(float(p.hours_per_week))))
    wins = list(p.study_windows or [])
    if wins:
        lo = min(int(w.start.split(":")[0]) for w in wins)
        hi = max(int(w.end.split(":")[0]) + (1 if int(w.end.split(":")[1]) else 0) for w in wins)
        out["preferred_daily_window"] = [lo, min(24, max(hi, lo + 1))]
    if p.max_item_minutes:
        out["max_session_minutes"] = int(p.max_item_minutes)
        out["min_session_minutes"] = min(15, int(p.max_item_minutes))
    return out


class CalendarObjectSource:
    """Makes the Calendar Object the recommender's only calendar (``JSONStore.calendar_source``).

    load: the student's calendar as the Calendar Object holds it (every event the student, the calendar agent
    or another agent wrote), so a replan sees the hackathon the student added and the block they moved.
    commit_plan: a committed plan's study blocks go in through the Calendar Agent's SYNC_STUDY_PLAN (pinned
    blocks preserved, HARD conflicts checked, older planner blocks in the horizon superseded) instead of into a
    private calendar.json copy.
    """

    def __init__(self, bridge: "PlanCalendarBridge"):
        self.bridge = bridge

    def load(self, student_id: str) -> Optional[dict[str, Any]]:
        # a competitive exam the student chose is one of their own events (calendar.add_exam, D35), so the
        # planner sees its deadline and plans the prep window
        return planner_calendar(self.bridge.c.service.store, student_id)

    def sync_preferences(self, student_id: str, prefs: Any) -> None:
        """Recommender preferences changed: the calendar object's own preferences follow."""
        patch = calendar_prefs_from(prefs)
        if patch:
            self.bridge.c.service.update_preferences(student_id, patch)

    def goal_tags(self, student_id: str) -> Optional[set[str]]:
        """Tags of the student's active goal profiles (None if the recommender does not know the student)."""
        rec = self.bridge.r
        # goals only: loading the whole student would load this calendar again (recursion)
        goals = rec.store.load_goals(student_id)
        if goals is None:
            return None
        profiles = rec.orch.engine.graph.goal_profiles
        return {t for g in goals.current() if g.profile_ref in profiles
                for t in profiles[g.profile_ref].tags}

    def commit_plan(self, student_id: str, plan: Any, now: Any) -> dict[str, Any]:
        out = self.bridge.push(student_id, window_start=now.isoformat())
        cal = out.pop("calendar", {}) or {}
        return {**out, **{k: cal.get(k) for k in ("created_count", "updated_count", "cancelled_count",
                                                  "preserved_pinned_count", "calendar_version") if k in cal}}


class CalendarReplanListener:
    """Replans the week after a calendar change nobody at the planner made, so pinned and moved blocks reconcile. It
    is the only automatic replan on a calendar change: only for a student who asked for a week, never for the
    planner's own writes, and one replan for a multi-step edit (``batch``)."""

    def __init__(self, recommendation: RecommendationService, calendar: Any):
        self.recommendation, self.calendar = recommendation, calendar
        self._lock = threading.Lock()
        self._busy: set[str] = set()          # replanning now: the planner's own sync raises events back
        self._batch: dict[str, bool] = {}     # student -> a change came in during the batch

    @contextmanager
    def batch(self, student_id: str, replan_after: bool = True):
        """Changes inside are held; on exit one replan runs if any came in. ``replan_after=False``: the caller
        replans itself, so none runs."""
        with self._lock:
            self._batch[student_id] = False
        try:
            yield
        finally:
            with self._lock:
                changed = self._batch.pop(student_id)
            if changed and replan_after:
                self._replan(student_id)

    def __call__(self, ev: dict[str, Any]) -> None:
        if ev.get("actor") == "PLANNER" or (ev.get("action") == "CREATE" and ev.get("busy") == "FREE"):
            return
        if ev.get("action") == "CREATE" and (ev.get("type") == "COMPETITIVE_EXAM" or ev.get("subtype") == "EXAM"):
            return  # an exam becomes a short-term goal (app.py exam_added), and that replans
        sid = ev.get("student_id")
        if not sid:
            return
        with self._lock:
            if sid in self._batch:
                self._batch[sid] = True
                return
        self._replan(sid)

    def _replan(self, sid: str) -> None:
        with self._lock:
            if sid in self._busy:
                return
            self._busy.add(sid)
        try:
            if self.recommendation.has_week(sid):
                self.recommendation.replan(sid, event="calendar.changed", now=self.calendar.now().isoformat(),
                                           include_plan=False)
        finally:
            with self._lock:
                self._busy.discard(sid)


def register_calendar_replan_listener(recommendation: RecommendationService, calendar: Any) -> CalendarReplanListener:
    listener = CalendarReplanListener(recommendation, calendar)
    calendar.replan_listener = listener
    calendar.service.event_bus.subscribe("calendar.changed", listener)
    return listener
