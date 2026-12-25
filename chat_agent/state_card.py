"""The state card (chat_agent_plan.md 3.2): computed by code from engine reads at the start of every turn, never
written by the model, so the goal, plan and recent evidence are never lost as the chat grows.

Only existing read tools are used. A read that fails leaves its line out and says so; it never fails the turn.
Results are cached per student for a short time and dropped after any applied write.

A student with no plan yet is not planned for here: the card says so and the agent offers to plan (goal, plan,
schedule are separate steps the student asks for).
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any, Optional

from .clock import Clock, iso
from .gateway import Gateway, inject
from .store import ChatStore

CACHE_S = 60.0


class StateCards:
    def __init__(self, gateway: Gateway, store: ChatStore, clock: Clock, prefetch: tuple = ()):
        self.gw, self.store, self.clock = gateway, store, clock
        self.prefetch = prefetch  # which reads go into the card (CHAT_PREFETCH); empty = all of them
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._goal_names: Optional[dict[str, str]] = None
        self._lock = threading.Lock()

    def invalidate(self, sid: str) -> None:
        with self._lock:
            self._cache.pop(sid, None)

    def _read(self, sid: str, tool: str, args: dict[str, Any]) -> tuple[Optional[dict[str, Any]], Optional[str]]:
        spec = self.gw.tool_specs().get(tool)
        if spec is None:
            return None, "unknown tool"
        env = self.gw.execute(tool, inject(spec, args, sid, iso(self.clock())))
        return (env.get("result"), None) if env.get("ok") else (None, env.get("error") or "error")

    def goal_names(self, sid: str) -> dict[str, str]:
        if self._goal_names is None:
            r, _ = self._read(sid, "recommendation.catalogue", {"what": "goals"})
            if r is None:
                return {}
            self._goal_names = {g["id"]: g["name"] for g in r.get("goals", [])}
        return self._goal_names

    def engine_facts(self, sid: str) -> dict[str, Any]:
        with self._lock:
            hit = self._cache.get(sid)
            if hit and time.monotonic() - hit[0] < CACHE_S:
                return hit[1]
        now = self.clock()
        week_start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        facts: dict[str, Any] = {"errors": {}}
        reads = {
            "record": ("recommendation.get_record", {}),
            "plan": ("recommendation.get_plan", {"part": "semester"}),
            "plans": ("recommendation.list_plans", {}),
            "week": ("calendar.query", {"from": iso(week_start), "to": iso(week_start + timedelta(days=7)),
                                        "types": ["STUDY_BLOCK", "ASSESSMENT"]}),
            "deadlines": ("calendar.deadline_horizon", {"from": iso(now), "horizon_days": 14}),
            "work": ("workbook.list_assignments", {}),
        }
        reads = {k: v for k, v in reads.items() if not self.prefetch or k in self.prefetch}
        # the reads are independent: run them at once, so the card costs one read's time, not six
        with ThreadPoolExecutor(max_workers=max(1, len(reads))) as pool:
            done = {k: pool.submit(self._read, sid, tool, args) for k, (tool, args) in reads.items()}
        for key, f in done.items():
            r, err = f.result()
            facts[key] = r
            if err:
                facts["errors"][key] = err
        with self._lock:
            self._cache[sid] = (time.monotonic(), facts)
        return facts

    @staticmethod
    def _item(a: dict[str, Any]) -> str:
        """A project's progress is its last check-in; an assignment's is its deliverables done."""
        done = [d.get("done") for d in a.get("deliverables") or []]
        checks = (a.get("extra") or {}).get("checkins") or []
        pct = checks[-1].get("progress") if checks else (round(100 * sum(map(bool, done)) / len(done)) if done else None)
        due = f", due {a['due_at'][:10]}" if a.get("due_at") else ""
        return f"{a['title']} ({a['kind']}, {a['status']}{'' if pct is None else f', {pct}%'}{due})"

    def _term_status(self, term: object) -> str:
        """Where the student is in the academic year today, with the calendar's dates, so "when does my semester
        end" is answered from data: past its term's end (the planner's rule) the term is over and the student is on
        the break, planning the next one (as recommendation_system replan does)."""
        try:
            term = str(term)
            today = self.clock().date()
            end = _term_end(term)
            nxt = _next(term)
        except Exception:  # noqa: BLE001  no term on the record
            return ""
        if today > end:
            head = (f"term status: {term} ended on {end.strftime('%a %d %b %Y')}; today is the break before {nxt}, "
                    f"and plans start at {nxt}")
            ask = [nxt, _next(nxt)]
        else:
            head = f"term status: in {term}, which ends on {end.strftime('%a %d %b %Y')}; next term {nxt}"
            ask = [term, nxt]
        dates = self.store.term_dates(ask) if hasattr(self.store, "term_dates") else {}
        parts = [f"{t}: " + ", ".join(f"{k} {v}" for k, v in d.items()) for t, d in ((t, dates.get(t)) for t in ask) if d]
        rule = (f"{nxt} by the term rule: runs to {_term_end(nxt).strftime('%a %d %b %Y')}" if nxt not in dates else "")
        return "; ".join([head] + parts + ([rule] if rule else [])) + (
            " (academic calendar; a term's exams go on the calendar only once its classes start)")

    def render(self, sid: str) -> str:
        """Only what every turn needs. Grades, credits, gaps and plan versions are read with tools when asked."""
        f = self.engine_facts(sid)
        out: list[str] = [f"student: {sid}", f"now: {iso(self.clock())}"]
        rec = f.get("record") or {}
        if rec:
            cur = ", ".join(c["code"] for c in rec.get("current", [])) or "none"
            out.append(f"programme {rec.get('programme_id')}, year {rec.get('current_year')}, current courses: {cur}"
                       + _terms(rec.get("current_term"), rec.get("current_year")))
            status = self._term_status(rec.get("current_term"))
            if status:
                out.append(status)
            hrs = rec.get("hours_per_week")
            wins = "; ".join(f"{','.join(str(d) for d in w.get('days') or [])} {w.get('start')}-{w.get('end')}"
                             for w in rec.get("study_windows") or [])
            out.append(f"study hours per week: {hrs if hrs is not None else 'not set'}; windows: {wins or 'none'}")
            # what the student typed on Profile > Preferences: for the buddy to know, never for planning
            pp = rec.get("profile_prefs") or {}
            say = {k: ", ".join(str(x.get("name", x.get("n", x))) if isinstance(x, dict) else str(x) for x in v) if isinstance(v, list)
                   else v for k, v in (pp | (pp.get("tags") or {})).items() if k != "tags"}
            say = {k: v for k, v in say.items() if v not in ("", [], None)}
            if say:
                out.append("profile preferences (what the student filled in; planning does not use them): "
                           + "; ".join(f"{k} {v}" for k, v in say.items()))
        plan = (f.get("plan") or {}).get("plan") or {}
        refs = rec.get("goals") or []  # the goal store, not the last saved plan: a goal set but not yet planned shows
        short = {g["goal_id"]: g for g in rec.get("short_goals", [])}
        if refs or short:
            names = self.goal_names(sid)
            long = [f"{r} ({names.get(r, '?')})" for r in refs if not r.startswith("custom:")]
            out.append("active goals: " + "; ".join(long + [
                f"short-term {g['goal_id']} by {g['target_date']} ({', '.join(k['skill_id'] for k in g['skills'])})" for g in short.values()]))
        step = ("no goal set yet" if not rec.get("goal_set") else "goal set, no plan yet" if not rec.get("plan_exists")
                else "goal set, the plan was built for the previous goal" if rec.get("plan_stale")
                else "plan built, no schedule yet" if not rec.get("schedule_exists") else "plan and schedule built")
        out.append(f"where they are: {step}")
        if rec.get("goal_set") and (not rec.get("plan_exists") or rec.get("plan_stale")):
            out.append("next step: plan their courses for the goal they have now. Offer it; when they agree or ask "
                       "for their courses, run recommendation.replan(event=plan.requested). Do not offer the goal again.")
        if rec and not rec.get("goal_set"):
            out.append("onboarding: the student has no goal yet, so nothing can be planned. Load the onboarding skill.")
        evs = (f.get("week") or {}).get("events")
        if evs is not None:
            by: dict[str, list[str]] = {"DONE": [], "MISSED": [], "SCHEDULED": []}
            for e in evs:
                by.setdefault(e.get("status", "SCHEDULED"), []).append(f"{e.get('title')} @ {e.get('start')}")
            out.append(f"this week: {len(by['DONE'])} done, {len(by['MISSED'])} missed, "
                       f"{len(by['SCHEDULED'])} upcoming")
            out += [f"  upcoming: {x}" for x in by["SCHEDULED"][:5]]
        dl = (f.get("deadlines") or {}).get("deadlines")
        if dl:
            out.append("deadlines (14 days): " + "; ".join(
                f"{d.get('title')} {d.get('start') or d.get('date') or ''}".strip() for d in dl[:5]))
        work = [a for a in (f.get("work") or {}).get("assignments", [])
                if a["kind"] in ("assignment", "project") and a["status"] in ("todo", "in_progress")]
        if work:
            out.append("open workbook items: " + "; ".join(self._item(a) for a in work[:6]))
        pins = self.store.last_applied(sid, "recommendation.set_pins")
        if pins:
            out.append("course locks set in chat: " + (", ".join(f"{p['code']} {p['term']}"
                                                                 for p in (pins["args"] or {}).get("pins", [])) or "none"))
        opened = self.store.open_actions(sid, self.clock())
        if opened:
            out.append("cards waiting for the student: " + "; ".join(f"{a['title']} ({a['action_id']})"
                                                                    for a in opened))
        running = self.store.runs(sid, "running")
        if running:
            out.append("subagents still running: " + "; ".join(f"{r['type']} ({r['agent_id']})" for r in running))
        errors = {k: v for k, v in f["errors"].items() if v != "GOAL_NEEDED"}
        if errors:
            out.append("could not read: " + ", ".join(f"{k} ({v})" for k, v in errors.items()))
        return "\n".join(out)


def _term_end(term: str):
    """The planner's term rule (recommendation_system/src/terms.py term_end_date): ODD ends 30 Nov (December is the
    winter break), EVEN ends 31 May."""
    from datetime import date
    y, kind = term.split("-")
    return date(int(y), 11, 30) if kind.upper() == "ODD" else date(int(y), 5, 31)


def _next(term: str) -> str:
    y, kind = term.split("-")
    return f"{y}-ODD" if kind.upper() == "EVEN" else f"{int(y) + 1}-EVEN"


def _terms(term: object, year: object = None) -> str:
    """The current and next term and semester number, worked out here so that no model guesses "next semester" (a
    2026-ODD student's next term is 2027-EVEN; year 3 ODD is semester 5). The term rule is
    recommendation_system/src/terms.py next_term; the semester is the one kb.v_semester_course uses."""
    try:
        y, kind = str(term).split("-")
        kind = kind.upper()
        nxt = f"{y}-ODD" if kind == "EVEN" else f"{int(y) + 1}-EVEN"
    except (ValueError, AttributeError):
        return ""
    out = f"; current term {term}, next term {nxt}"
    try:
        sem = (int(year) - 1) * 2 + (2 if kind == "EVEN" else 1)  # type: ignore[arg-type]
        out += f"; current semester {sem}, next semester {sem + 1}"
    except (TypeError, ValueError):
        pass
    return out
