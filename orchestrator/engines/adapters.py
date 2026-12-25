"""Engine adapters: the kernel speaks to every engine through one EngineCommand -> EngineResult shape (I/O 3).

The engines are reached in-process through the Agent Gateway's ToolRegistry, so the gateway's argument
checks, error codes and audit log apply to every kernel call. A dry run and a real run differ only in
``mode``. Nothing inside the engines changes (main 1):

* goal, priority and preference dry runs run the real recommender on a throw-away copy of the student's
  files (sandbox), so the diff the student sees is the one the real run would produce;
* the semester solver has no "pinned course" input, so PLAN.pin_course is checked here against the same KB
  rules (offering term, prerequisites, credit cap, timetable slot) and the pin is kept in orchestrator state;
* the assessment engine has no booking or cadence API, so ASSESS.schedule books a FLEXIBLE ASSESSMENT event
  through the calendar tools and cadence lives in orchestrator state (``assessment_settings``).
"""
from __future__ import annotations

import logging
import time as _time
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional

from orchestrator.contracts.schemas import EngineCommand, EngineResult, PlanDiff
from orchestrator.memory.stores import StateStore, parse_dt

log = logging.getLogger(__name__)

CALLER = "orchestrator_kernel"


# ---------------------------------------------------------------- terms (same convention as the recommender)
def parse_term(t: str) -> tuple[int, str]:
    y, k = t.split("-")
    return int(y), k.upper()


def term_key(t: str) -> tuple[int, int]:
    y, k = parse_term(t)
    return y, 0 if k == "EVEN" else 1


def next_term(t: str) -> str:
    y, k = parse_term(t)
    return f"{y}-ODD" if k == "EVEN" else f"{y + 1}-EVEN"


def term_start(t: str) -> date:
    y, k = parse_term(t)
    return date(y, 1, 1) if k == "EVEN" else date(y, 7, 20)  # as recommendation_system.src.terms.term_start_date


def term_label(t: str) -> str:
    y, k = parse_term(t)
    return f"the {'even' if k == 'EVEN' else 'odd'} semester ({t})"


_ACAD: Optional[tuple[float, list[dict[str, Any]]]] = None
_ACAD_TTL_S = 60.0  # the academic calendar changes only on a re-ingest or an admin edit


def _academic_events() -> list[dict[str, Any]]:
    """Every academic-calendar event from kb.academic_event (D35), in the source file's shape. No database: no
    events, and registration_dates falls back to its estimates (its ``source`` says so)."""
    global _ACAD
    import time
    if _ACAD is not None and time.monotonic() - _ACAD[0] < _ACAD_TTL_S:
        return _ACAD[1]
    try:
        import psycopg
        from psycopg.rows import dict_row

        from backend.app.db.database import kb_database_url
        with psycopg.connect(kb_database_url(), row_factory=dict_row, autocommit=True) as c:
            rows = c.execute("SELECT term_alias, kind, activity, audience, start_date, end_date "
                             "FROM kb.academic_event WHERE invalid_at IS NULL ORDER BY start_date, ord").fetchall()
        evs = [{"term_alias": r["term_alias"], "kind": r["kind"], "activity": r["activity"], "audience": r["audience"],
                "start": r["start_date"].isoformat(), "end": r["end_date"].isoformat()} for r in rows]
    except Exception:  # noqa: BLE001  no database or table: estimates (registration_dates reports "estimated")
        evs = []
    _ACAD = (time.monotonic(), evs)
    return evs


def _prev_term(t: str) -> str:
    y, k = parse_term(t)
    return f"{y}-EVEN" if k == "ODD" else f"{y - 1}-ODD"


def registration_dates(t: str) -> dict[str, Any]:
    """Pre-registration opening and add/drop close for term ``t`` (``2027-ODD``), from the ingested academic
    calendar (data/kb). Pre-registration for a term is held during the term before it (Academic
    Pre-registration for 2027-ODD runs 5-14 Apr 2027, in 2026-27-II). Terms the calendar does not cover yet fall
    back to estimates from the term start; ``source`` says which."""
    out: dict[str, Any] = {}
    evs = [e for e in _academic_events() if e.get("audience") in (None, "Students")]
    prev = _prev_term(t)
    pre = sorted(e["start"] for e in evs if e.get("term_alias") == prev and e.get("kind") == "PRE_REGISTRATION"
                 and "academic" in str(e.get("activity", "")).lower())
    add = sorted(e["end"] or e["start"] for e in evs if e.get("term_alias") == t and e.get("kind") == "ADD_DROP")
    if pre:
        out["pre_registration_opens"] = date.fromisoformat(pre[0])
    if add:
        out["add_drop_close"] = date.fromisoformat(add[-1])
    s = term_start(t)
    est = {"pre_registration_opens": s - timedelta(days=21), "add_drop_close": s + timedelta(days=14)}
    out["source"] = "academic_calendar" if len(out) == 2 else ("partly estimated" if out else "estimated")
    return {**est, **out}


class KB:
    def __init__(self, kb: Any):
        self.kb = kb
        self.courses = {c.code: c for c in kb.structure.courses}
        self.skills = {s.id: s for s in kb.competency.skills}
        self.topics = {t.id: t for t in kb.competency.topics}
        self.goals = {g.id: g for g in kb.competency.goal_profiles}
        self.resources = {r.id: r for r in kb.content.resources}
        self.rules = kb.rules
        self.ug_rules: dict[str, Any] = {}
        try:
            from recommendation_system.src.rulebook import cached_rulebook
            rb = cached_rulebook()
            self.ug_rules = {r.id: r for r in rb.rules}
            self.ug_parameters = rb.parameters
        except Exception:  # noqa: BLE001  no rulebook: rule questions fall back to "I don't have that"
            self.ug_parameters = {}

    def topic_label(self, tid: str) -> str:
        t = self.topics.get(tid)
        return t.title if t else tid


    @staticmethod
    def prereq_ok(expr: Any, have: set[str]) -> bool:
        if expr is None:
            return True
        if isinstance(expr, str):
            return expr in have
        if isinstance(expr, dict):
            if "AND" in expr:
                return all(KB.prereq_ok(x, have) for x in expr["AND"])
            if "OR" in expr:
                return any(KB.prereq_ok(x, have) for x in expr["OR"])
        if isinstance(expr, list):
            return all(KB.prereq_ok(x, have) for x in expr)
        return True

    @staticmethod
    def prereq_codes(expr: Any) -> list[str]:
        if expr is None:
            return []
        if isinstance(expr, str):
            return [expr]
        if isinstance(expr, dict):
            return [c for v in expr.values() for c in KB.prereq_codes(v)]
        if isinstance(expr, list):
            return [c for v in expr for c in KB.prereq_codes(v)]
        return []


# ---------------------------------------------------------------- adapters
class EngineError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@lru_cache(maxsize=1)
def kb_refresh_s() -> float:
    """``orchestrator.kb_refresh_s``: how often the chat checks whether the engine KB changed (D98)."""
    import yaml
    path = Path(__file__).resolve().parents[2] / "config" / "thresholds.yaml"
    try:
        cfg = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("orchestrator") or {}
    except OSError:
        cfg = {}
    return float(cfg.get("kb_refresh_s", 5))


class Engines:
    def __init__(self, registry: Any, recommendation: Any, state: StateStore, clock: Callable[[], datetime]):
        self.reg, self.rec, self.state, self.clock = registry, recommendation, state, clock
        self._kb_fp = self._fingerprint()
        self._kb = KB(recommendation.store.load_kb())
        self._kb_checked = _time.monotonic()
        self._applied: dict[str, EngineResult] = {}
        self.last_plan_error: Optional[str] = None  # why the last ensure_plan built nothing

    # -------------------------------------------------- the engine KB, kept current
    def _fingerprint(self) -> Optional[tuple]:
        """The Postgres store's one-query KB fingerprint; None for a store without one (the JSON test KBs)."""
        store = self.rec.store
        fp = getattr(store, "_kb_fingerprint", None)
        if fp is None:
            return None
        try:
            return fp(store.conn())
        except Exception as e:  # noqa: BLE001  a database hiccup keeps the KB already loaded
            log.warning("KB fingerprint failed: %s", str(e)[:160])
            return None

    @property
    def kb(self) -> KB:
        """The engine KB. Loaded once at start before; an admin edit (a new course, D98) then stayed invisible to the
        chat until a restart. Now reloaded when the fingerprint moves, checked at most every kb_refresh_s."""
        now = _time.monotonic()
        if now - self._kb_checked >= kb_refresh_s():
            self._kb_checked = now
            fp = self._fingerprint()
            if fp is not None and fp != self._kb_fp:
                self._kb, self._kb_fp = KB(self.rec.store.load_kb()), fp
                log.info("engine KB reloaded (%d courses)", len(self._kb.courses))
        return self._kb

    @kb.setter
    def kb(self, value: KB) -> None:
        self._kb = value
        self._kb_checked = _time.monotonic()

    # -------------------------------------------------- gateway calls
    def tool(self, name: str, args: dict[str, Any]) -> Any:
        try:
            env = self.reg.execute(name, args, caller=CALLER)
        except Exception as e:  # noqa: BLE001  an engine crash is an error result, never a crashed turn
            raise EngineError("ENGINE_EXCEPTION", f"{name}: {type(e).__name__}: {str(e)[:200]}") from e
        if not env.get("ok"):
            raise EngineError(env.get("error") or "ERROR", env.get("message") or name)
        return env["result"]

    def has_tool(self, name: str) -> bool:
        try:
            self.reg.resolve(name)
            return True
        except Exception:  # noqa: BLE001
            return False

    def now_iso(self) -> str:
        return self.clock().isoformat(timespec="seconds")

    # -------------------------------------------------- read helpers (state card, facts)
    def student(self, sid: str) -> Any:
        return self.rec.store.load_student(sid)

    def current_plan(self, sid: str) -> Optional[dict[str, Any]]:
        try:
            return self.tool("recommendation.get_plan", {"student_id": sid})["plan"]
        except EngineError:
            return None

    def ensure_plan(self, sid: str) -> Optional[dict[str, Any]]:
        p = self.current_plan(sid)
        if p is None:
            self.last_plan_error = None
            try:
                out = self.tool("recommendation.replan", {"student_id": sid, "event": "initial",
                                                          "now": self.now_iso(), "include_plan": False})
            except EngineError as e:
                self.last_plan_error = f"EngineError: {e}"[:300]
                return None
            p = self.current_plan(sid)
            if p is None and isinstance(out, dict) and not out.get("committed"):
                # the planner ran but its plan failed validation: say which rules, instead of "no plan" with no
                # reason (the caller records it; the buddy can then ask for the missing input)
                refs = sorted({v.get("ref") or v.get("code") for v in out.get("validation") or []} - {None})
                self.last_plan_error = "plan not committed: validation failed (" + ", ".join(refs)[:240] + ")"
        return p

    def calendar_events(self, sid: str, start: datetime, end: datetime, types: Optional[list[str]] = None
                        ) -> list[dict[str, Any]]:
        if not self.has_tool("calendar.query"):
            return []
        args: dict[str, Any] = {"student_id": sid, "from": start.isoformat(), "to": end.isoformat()}
        if types:
            args["types"] = types
        try:
            return self.tool("calendar.query", args).get("events", [])
        except EngineError:
            return []


    # -------------------------------------------------- dispatch
    def run(self, cmd: EngineCommand) -> EngineResult:
        if cmd.mode == "APPLY" and cmd.idempotency_key in self._applied:
            return self._applied[cmd.idempotency_key]  # a retry never runs twice
        # the commands the memory panel and the scheduler still run; the chat's own changes are chat_agent's (D122)
        fn = {"PLAN.pin_course": self._pin_course, "PREF.update": self._pref, "CAL.add_event": self._cal_event,
              "ASSESS.schedule": self._assess_schedule}.get(cmd.command)
        if fn is None:
            return EngineResult(command_id=cmd.command_id, status="ERROR", reason_codes=["NO_ENGINE_FOR_COMMAND"])
        try:
            res = fn(cmd)
        except EngineError as e:
            res = EngineResult(command_id=cmd.command_id, status="ERROR", reason_codes=[e.code],
                               data={"message": str(e)})
        except TimeoutError:
            res = EngineResult(command_id=cmd.command_id, status="TIMEOUT", reason_codes=["ENGINE_TIMEOUT"])
        except Exception as e:  # noqa: BLE001  an engine crash is an answer ("nothing changed"), never a broken turn
            log.exception("engine crashed on %s %s", cmd.command, cmd.mode)
            res = EngineResult(command_id=cmd.command_id, status="ERROR", reason_codes=["ENGINE_CRASHED"],
                               data={"message": f"{type(e).__name__}: {str(e)[:200]}"})
        if cmd.mode == "APPLY" and res.status == "OK":
            self._applied[cmd.idempotency_key] = res
            while len(self._applied) > 2000:  # bounded: retries come within minutes, not days
                self._applied.pop(next(iter(self._applied)))
        return res

    # -------------------------------------------------- plan diff mapping
    @staticmethod
    def map_diff(d: dict[str, Any], dry: bool) -> PlanDiff:
        def mv(x: dict[str, Any]) -> dict[str, str]:
            return {"code": str(x.get("code") or x.get("resource_id")),
                    "from_term": str(x.get("from_term") or x.get("from") or ""),
                    "to_term": str(x.get("to_term") or x.get("to") or "")}

        return PlanDiff(
            from_version=d.get("from_version"), to_version=None if dry else d.get("to_version"),
            courses_added=[{"code": str(x.get("code") or x.get("resource_id")), "term": str(x.get("term", ""))}
                           for x in d.get("courses_added", []) + d.get("open_courses_added", [])],
            courses_moved=[mv(x) for x in d.get("courses_moved", [])],
            courses_dropped=[{"code": str(x.get("code") or x.get("resource_id")), "term": str(x.get("term", ""))}
                             for x in d.get("courses_removed", []) + d.get("open_courses_removed", [])],
            events_created=[str(x.get("rec_id") or x.get("title")) for x in d.get("blocks_created", [])],
            events_moved=[str(x.get("rec_id") or x.get("title")) for x in d.get("blocks_moved", [])],
            events_cancelled=[str(x.get("rec_id") or x.get("title")) for x in d.get("blocks_cancelled", [])],
            explanations=list(d.get("explanations", []))[:8])

    @staticmethod
    def cost_of(d: dict[str, Any]) -> dict[str, float]:
        return {"credits_delta": float(sum((d.get("credit_load_delta") or {}).values())),
                "weekly_hours_delta": round(sum((d.get("weekly_minutes_delta") or {}).values()) / 60.0, 1)}

    def _replan_result(self, cmd: EngineCommand, out: dict[str, Any], dry: bool, codes: list[str]) -> EngineResult:
        rp = out.get("replan", out)
        d = rp.get("diff", {})
        ok = rp.get("validation_ok", True)
        res = EngineResult(command_id=cmd.command_id, status="OK" if ok else "INFEASIBLE",
                           diff=self.map_diff(d, dry), cost=self.cost_of(d),
                           unsat_core=[self._core_entry(v) for v in rp.get("validation", []) if not ok],
                           reason_codes=codes + ([] if ok else ["VALIDATION_FAILED"]))
        if rp.get("rule_warnings"):
            res.data["rule_warnings"] = [self._core_entry(v) for v in rp["rule_warnings"]]
        if rp.get("verification"):
            res.data["verification"] = rp["verification"]
        if not dry:
            res.new_versions = [{"entity": "plan", "id": cmd.student_id, "version": rp.get("plan_version")}]
        return res

    @staticmethod
    def _core_entry(v: dict[str, Any]) -> dict[str, str]:
        """A validation issue as an unsat-core entry; UG-rulebook issues carry their rule id and manual section."""
        det = v.get("details") or {}
        if det.get("rule_id"):
            return {"rule_id": det["rule_id"], "text": v["message"], "source": str(det.get("source", "")),
                    "kind": v["code"]}
        return {"rule_id": v["code"], "text": v["message"]}

    # -------------------------------------------------- sandbox: the real engine on a copy
    def sandbox(self, sid: str, fn: Callable[[Any], dict[str, Any]]) -> dict[str, Any]:
        from recommendation_system.src.service import RecommendationService

        # writes stay in memory, for any store; the overlay reads the real calendar and never writes it
        svc = RecommendationService(store=self.rec.store.overlay())
        return fn(svc)

    # -------------------------------------------------- calendar changed -> the plan follows
    def calendar_changed(self, sid: str) -> Optional[dict[str, Any]]:
        """Replan with calendar.changed for a change the calendar did not announce (events it marked missed). A change
        made through the calendar tools is already followed by the gateway's own replan (one place, D196)."""
        if not self.has_tool("recommendation.replan"):
            return None
        try:
            out = self.tool("recommendation.replan", {"student_id": sid, "event": "calendar.changed",
                                                      "now": self.now_iso(), "include_plan": False})
        except EngineError:
            return None
        return {"plan_version": out.get("plan_version"), "committed": out.get("committed"),
                "calendar_sync": out.get("calendar_sync")}

    # -------------------------------------------------- PLAN.pin_course
    def pin_check(self, sid: str, code: str, term: str) -> EngineResult:
        st = self.student(sid)
        c = self.kb.courses.get(code)
        core: list[dict[str, str]] = []
        codes: list[str] = []
        plan = self.current_plan(sid) or {}
        terms = {t["term"]: t for t in (plan.get("semester_plan") or {}).get("terms", [])}
        prof = st.profile
        if c is None:
            return EngineResult(command_id="", status="ERROR", reason_codes=["UNKNOWN_COURSE"])
        if code in prof.completed_codes:
            core.append({"rule_id": "ALREADY_COMPLETED", "text": f"{code} is already completed"})
        if term_key(term) < term_key(prof.current_term):
            core.append({"rule_id": "PAST_TERM", "text": f"{term} has already started or passed"})
        if parse_term(term)[1] not in c.offered_in:
            core.append({"rule_id": "NOT_OFFERED", "text": f"{code} is offered only in {'/'.join(c.offered_in)} terms"})
        # prerequisites: completed + current + anything the plan puts before that term + earlier pins
        have = set(prof.completed_codes) | set(prof.current_courses)
        for t, row in terms.items():
            if term_key(t) < term_key(term):
                have |= {x["code"] for x in row["courses"]}
        for p in self.state.load(sid)["pins"]:
            if term_key(p["term"]) < term_key(term):
                have.add(p["course_code"])
        if not KB.prereq_ok(c.prereq_expr, have):
            missing = [p for p in KB.prereq_codes(c.prereq_expr) if p not in have]
            joiner = " or " if isinstance(c.prereq_expr, dict) and "OR" in c.prereq_expr else ", "
            core.append({"rule_id": "PREREQ_UNMET", "text": f"needs {joiner.join(missing)} first"})
        else:
            codes.append("PREREQS_MET")
        row = terms.get(term, {"courses": [], "open_courses": [], "total_credits": 0})
        in_term = {x["code"] for x in row["courses"]}
        diff = PlanDiff(from_version=plan.get("plan_version"), to_version=None)
        moved_from = next((t for t, r in terms.items() if t != term and code in {x["code"] for x in r["courses"]}),
                          None)
        hours = round(c.credits * 0.375, 1)  # placeholder: 1 credit ~ 22.5 min of weekly self-study
        if code in in_term:
            codes.append("ALREADY_IN_PLAN_TERM")
            hours = 0.0
        elif moved_from:
            diff.courses_moved.append({"code": code, "from_term": moved_from, "to_term": term})
        else:
            diff.courses_added.append({"code": code, "term": term})
        cap = prof.credit_cap_overrides.get(term, self.kb.rules.max_credits_per_term)
        total = int(row.get("total_credits", 0)) + (0 if code in in_term else c.credits)
        if total > cap:
            # make room by moving the least important open course / elective one term later
            movable = [x for x in row.get("open_courses", [])] + [x for x in row["courses"]
                                                                   if x.get("slot") in ("OE", "DE")]
            if movable:
                m = movable[0]
                diff.courses_moved.append({"code": m.get("code") or m.get("resource_id") or "OE-slot",
                                           "from_term": term, "to_term": next_term(term)})
                codes.append("MOVES_ELECTIVE_FOR_CAP")
            else:
                core.append({"rule_id": "CREDIT_CAP", "text": f"{term} would have {total} credits, cap is {cap}"})
        else:
            codes.append("UNDER_CREDIT_CAP")
        slot = getattr(c, "timetable_slot", None)
        clash = [x["code"] for x in row["courses"] if x["code"] != code and slot and
                 getattr(self.kb.courses.get(x["code"]), "timetable_slot", None) == slot]
        if clash:
            core.append({"rule_id": "TIMETABLE_CLASH", "text": f"clashes with {clash[0]} (slot {slot})"})
        warnings, rb_meta = self.rulebook_check(sid, code, term, diff, core, codes)
        if core:
            options = []
            t2 = next_term(term)
            for _ in range(4):
                if parse_term(t2)[1] in c.offered_in:
                    options.append({"option_id": f"opt_{t2}", "label_template": f"Take {code} in {t2} instead",
                                    "diff": PlanDiff(courses_added=[{"code": code, "term": t2}]).model_dump()})
                    break
                t2 = next_term(t2)
            return EngineResult(command_id="", status="INFEASIBLE", unsat_core=core, options=options,
                                reason_codes=[x["rule_id"] for x in core],
                                data={"course": code, "term": term, "rule_warnings": warnings, "rulebook": rb_meta})
        return EngineResult(command_id="", status="OK", diff=diff,
                            cost={"credits_delta": 0.0 if code in in_term else float(c.credits),
                                  "weekly_hours_delta": hours},
                            reason_codes=codes, data={"course": code, "term": term, "rule_warnings": warnings,
                                                      "rulebook": rb_meta})

    # UG-rulebook rule ids that restate a pin check above; their citation is attached to that entry instead
    RULE_ALIASES = {"7.1.3-OFFERED": "NOT_OFFERED", "6.1.1-PREREQ": "PREREQ_UNMET", "6.1-NO-CLASH": "TIMETABLE_CLASH",
                    "6.1.5-MAX-LOAD": "CREDIT_CAP"}

    def rulebook_check(self, sid: str, code: str, term: str, diff: PlanDiff, core: list[dict[str, str]],
                       codes: list[str]) -> tuple[list[dict[str, str]], dict[str, Any]]:
        """Verify the hypothetical plan (current plan + this pin, with any elective it moves) against the UG
        rulebook. Only violations the pin introduces count: the same check on the unedited plan is the baseline.
        Hard ones join the unsat core with their manual citation; soft ones come back as warnings."""
        if not self.has_tool("recommendation.check_plan_rules"):
            return [], {"checked": False}
        edits = [{"op": "add", "code": x["code"], "term": x["term"]} for x in diff.courses_added]
        edits += [{"op": "move", "code": x["code"], "term": x["to_term"]} for x in diff.courses_moved
                  if x["code"] != "OE-slot"]
        try:
            after = self.tool("recommendation.check_plan_rules", {"student_id": sid, "edits": edits})
            before = self.tool("recommendation.check_plan_rules", {"student_id": sid}) if edits else after
        except EngineError:
            codes.append("RULEBOOK_UNAVAILABLE")
            return [], {"checked": False}

        def witnesses(rep: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
            return [(r, w) for r in rep.get("results", []) if r["outcome"] == "VIOLATED" for w in r["witnesses"]
                    if not w.get("waived_by")]

        old = {(r["rule_id"], w["message"]) for r, w in witnesses(before)} if edits else set()
        warnings: list[dict[str, str]] = []
        by_id = {x["rule_id"]: x for x in core}
        for r, w in witnesses(after):
            if (r["rule_id"], w["message"]) in old:
                continue
            if not r["hard"]:
                warnings.append({"rule_id": r["rule_id"], "text": w["message"], "source": r["source"],
                                 "weight": str(r["weight"])})
                continue
            alias = self.RULE_ALIASES.get(r["rule_id"])
            if alias in by_id:
                by_id[alias].setdefault("source", r["source"])
                by_id[alias].setdefault("ug_rule_id", r["rule_id"])
            elif r["rule_id"] not in by_id:
                by_id[r["rule_id"]] = {"rule_id": r["rule_id"], "text": w["message"], "source": r["source"]}
                core.append(by_id[r["rule_id"]])
        cov = after.get("coverage", {}).get("counts", {})
        if not core:
            codes.append("UG_RULES_OK")
        return warnings, {"checked": True, "rulebook_sha256": after.get("rulebook_sha256"), "coverage": cov}

    def _pin_course(self, cmd: EngineCommand) -> EngineResult:
        sid, code, term = cmd.student_id, str(cmd.args["course_code"]), str(cmd.args["term"])
        res = self.pin_check(sid, code, term)
        res.command_id = cmd.command_id
        if cmd.mode == "APPLY" and res.status == "OK":
            plan_v = (self.current_plan(sid) or {}).get("plan_version", 0)

            def put(d: dict[str, Any]) -> int:
                d["pins"] = [p for p in d["pins"] if p["course_code"] != code]
                d["pins"].append({"course_code": code, "term": term, "pinned_at": self.now_iso(),
                                  "plan_version": plan_v, "version": len(d["pins"]) + 1})
                return len(d["pins"])

            n = self.state.update(sid, put)
            res.diff.to_version = (res.diff.from_version or 0) + 1 if res.diff else None
            res.new_versions = [{"entity": "pin", "id": f"{sid}:{code}", "version": n}]
            res.data["undo"] = {"command": "UNPIN", "course_code": code}
            synced = self.sync_pins(sid)
            if synced is not None:
                v = (synced.get("replan") or {}).get("plan_version")
                if v:
                    res.new_versions.append({"entity": "plan", "id": sid, "version": v})
                res.data["unplaced"] = [p for p in synced.get("unplaced_pins", []) if p.get("code") == code]
        return res


    def sync_pins(self, sid: str) -> Optional[dict[str, Any]]:
        """The recommender plans from the student's pins: push the current set and replan."""
        if not self.has_tool("recommendation.set_pins"):
            return None
        pins = [{"code": p["course_code"], "term": p["term"]} for p in self.state.load(sid)["pins"]]
        try:
            return self.tool("recommendation.set_pins", {"student_id": sid, "pins": pins, "now": self.now_iso()})
        except EngineError:
            return None


    # -------------------------------------------------- PREF.update, PLAN.reject_item
    def _pref_patch(self, a: dict[str, Any], sid: Optional[str] = None) -> dict[str, Any]:
        f, v = a["field"], a["value"]
        if f == "no_study_days":
            # remove those weekdays (0 = Monday) from every study window; the other days are untouched
            days = {int(d) for d in (v if isinstance(v, list) else [v])}
            if not days <= set(range(7)):
                raise EngineError("INVALID_REQUEST", f"weekdays must be 0-6, got {sorted(days)}")
            wins = self.student(sid).preferences.study_windows if sid else []
            out = []
            for w in wins:
                keep = [d for d in w.days if d not in days]
                if keep:
                    out.append({"days": keep, "start": w.start, "end": w.end})
            if not out:
                raise EngineError("INVALID_REQUEST", "that would leave no study time in the week")
            return {"study_windows": out}
        if f == "avoid_windows":
            # "17:00-21:00@4": cut that time range out of the study windows on the named days (a busy evening),
            # keeping whatever is left before or after it; a no-study day would drop the whole day instead
            def mins(t: str) -> int:
                h, _, m = t.partition(":")
                return int(h) * 60 + int(m or 0)

            def hhmm(x: int) -> str:
                return f"{x // 60:02d}:{x % 60:02d}"
            cuts = []
            for w in (v if isinstance(v, list) else [v]):
                rng_, _, named = str(w).partition("@")
                s, e = rng_.split("-")
                ds = {int(d) for d in named.split(",")} if named else set(range(7))
                if not ds <= set(range(7)) or mins(s) >= mins(e):
                    raise EngineError("INVALID_REQUEST", f"bad window {w}")
                cuts.append((ds, mins(s), mins(e)))
            wins = self.student(sid).preferences.study_windows if sid else []
            out: list[dict[str, Any]] = []
            for w in wins:
                for d in w.days:
                    parts = [(mins(w.start), mins(w.end))]
                    for ds, cs, ce in cuts:
                        if d in ds:
                            parts = [p for a0, b0 in parts for p in ((a0, min(b0, cs)), (max(a0, ce), b0)) if p[0] < p[1]]
                    for a0, b0 in parts:
                        out.append({"days": [d], "start": hhmm(a0), "end": hhmm(b0)})
            if wins and not out:
                raise EngineError("INVALID_REQUEST", "that would leave no study time in the week")
            # merge identical ranges back into multi-day windows
            merged: dict[tuple[str, str], list[int]] = {}
            for o in out:
                merged.setdefault((o["start"], o["end"]), []).extend(o["days"])
            return {"study_windows": [{"days": sorted(ds), "start": s, "end": e} for (s, e), ds in merged.items()]}
        if f == "hours_per_week":
            return {"hours_per_week": float(v)}
        if f == "max_item_minutes":
            return {"max_item_minutes": int(v)}
        if f == "preferred_windows":
            # a new time of day keeps the days the student studies on (a removed no-study day stays removed)
            cur = self.student(sid).preferences.study_windows if sid else []
            days = sorted({d for w in cur for d in w.days}) or [0, 1, 2, 3, 4, 5, 6]
            wins = v if isinstance(v, list) else [v]
            out = []
            for w in wins:
                # "18:00-21:00@0,1,2,3,4": the days the student named for this window (Q16: one window used to
                # cover every day, so "weekdays 6-9 pm and Sunday mornings" lost Sunday's morning)
                rng_, _, named = str(w).partition("@")
                s, e = rng_.split("-")
                out.append({"days": [int(d) for d in named.split(",")] if named else days, "start": s, "end": e})
            touched = {d for w in out for d in w["days"]}
            if all("@" in str(w) for w in wins) and len(touched) <= 2:
                # a change for one or two named days ("mornings on weekends"): the other days keep their windows.
                # Replacing the whole list wiped the weekday windows (review 3 Q23). A whole-week statement
                # ("weekdays 6-9 pm and Sunday mornings") still replaces the schedule
                for w in cur:
                    keep = [d for d in w.days if d not in touched]
                    if keep:
                        out.append({"days": keep, "start": w.start, "end": w.end})
            return {"study_windows": out}
        if f == "formats":
            # the student picks groups (VIDEO / TEXT / INTERACTIVE); the recommender scores item formats, so the
            # weights go under those (an "INTERACTIVE" key alone would be ignored by the scorer)
            from recommendation_system.src.models import FORMAT_GROUPS, UNCHOSEN_FORMAT_WEIGHT
            chosen = {str(x).upper() for x in (v if isinstance(v, list) else [v])}
            unknown = chosen - set(FORMAT_GROUPS)
            if unknown:
                raise EngineError("INVALID_REQUEST", f"unknown formats {sorted(unknown)}")
            return {"format_weights": {fmt: 1.0 if group in chosen else UNCHOSEN_FORMAT_WEIGHT
                                       for group, fmts in FORMAT_GROUPS.items() for fmt in fmts}}
        if f == "excluded_subjects":
            # "never put maths in my plan": a configured subject name (recommender.student_policy.exclusions); the
            # recommender then plans nothing of it except courses the programme requires
            from recommendation_system.src.student_policy import subject_aliases
            aliases = subject_aliases()
            words = [str(x).lower().strip() for x in (v if isinstance(v, list) else [v])]
            names = sorted({aliases[w] for w in words if w in aliases})
            unknown = [w for w in words if w not in aliases]
            if unknown:
                raise EngineError("INVALID_REQUEST", f"unknown subjects {unknown}; known: {sorted(set(aliases.values()))}")
            cur = self.student(sid).preferences.excluded_subjects if sid else []
            return {"excluded_subjects": sorted(set(cur) | set(names))}
        if f == "goal_hours":
            # {goal profile id or "id1+id2": hours}: each goal (or group) gets its own weekly hours
            if not isinstance(v, dict) or not v:
                raise EngineError("INVALID_REQUEST", "goal_hours must map a goal (or goals joined by '+') to hours")
            cur = dict(self.student(sid).preferences.goal_hours) if sid else {}
            try:
                cur.update({str(k): float(h) for k, h in v.items()})
            except (TypeError, ValueError) as e:
                raise EngineError("INVALID_REQUEST", f"goal hours must be numbers: {e}") from e
            if any(h < 0 or h > 80 for h in cur.values()):
                raise EngineError("INVALID_REQUEST", "goal hours must be between 0 and 80 a week")
            return {"goal_hours": cur}
        if f == "exam_mode":  # the recommender's Preferences.exam_mode validates the value
            return {"exam_mode": v}
        raise EngineError("INVALID_REQUEST", f"unknown preference field {f}")

    def _move_once_plan(self, sid: str, day: date, window: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]],
                                                                          list[dict[str, Any]]]:
        """That day's study blocks placed, in order, inside ``window`` around the day's busy events:
        (moves, unplaced, blocks)."""
        tz = self.clock().tzinfo or timezone.utc
        d0 = datetime.combine(day, time(0, 0), tz)
        evs = [e for e in self.calendar_events(sid, d0, d0 + timedelta(days=1)) if e.get("status") != "CANCELLED"]
        blocks = sorted([e for e in evs if e.get("type") == "STUDY_BLOCK"], key=lambda e: str(e["start"]))
        s_t, _, e_t = window.partition("-")
        ws = datetime.combine(day, datetime.strptime(s_t, "%H:%M").time(), tz)
        we = datetime.combine(day, datetime.strptime("23:59" if e_t == "24:00" else e_t, "%H:%M").time(), tz)
        ws = max(ws, self.clock())
        busy = sorted([(parse_dt(e["start"]), parse_dt(e["end"])) for e in evs
                       if e.get("type") != "STUDY_BLOCK" and e.get("busy") == "BUSY" and not e.get("all_day")])
        moves, unplaced, cur = [], [], ws
        gap = timedelta(minutes=10)
        for b in blocks:
            bs, be = parse_dt(b["start"]), parse_dt(b["end"])
            if ws <= bs and be <= we:
                continue  # already inside the window
            dur, t = be - bs, cur
            for s, e in busy:
                if t + dur <= s:
                    break
                if e > t:
                    t = e
            if t + dur > we:
                unplaced.append({"event_id": b["event_id"], "title": b.get("title", "")})
                continue
            moves.append({"event_id": b["event_id"], "title": b.get("title", ""), "old_start": str(b["start"]),
                          "old_end": str(b["end"]), "new_start": t.isoformat(), "new_end": (t + dur).isoformat()})
            busy = sorted(busy + [(t, t + dur)])
            cur = t + dur + gap
        return moves, unplaced, blocks

    def _move_events(self, sid: str, moves: list[dict[str, Any]], back: bool = False) -> None:
        for m in moves:
            s, e = (m["old_start"], m["old_end"]) if back else (m["new_start"], m["new_end"])
            self.tool("calendar.user_edit", {"student_id": sid, "payload": {
                "action": "MOVE", "event_id": m["event_id"], "patch": {"start": s, "end": e},
                "reason": "student asked to move it once" if not back else "undo"}})

    def _pref(self, cmd: EngineCommand) -> EngineResult:
        sid, a = cmd.student_id, dict(cmd.args)
        if a["field"] == "move_once":
            # a one-off move of one day's blocks (RC1): the standing study window stays as it is
            moves, unplaced, blocks = self._move_once_plan(sid, date.fromisoformat(str(a["day"])), str(a["window"]))
            if not blocks:
                return EngineResult(command_id=cmd.command_id, status="INFEASIBLE", reason_codes=["NOTHING_TO_MOVE"])
            if not moves:
                return EngineResult(command_id=cmd.command_id, status="INFEASIBLE", reason_codes=["NO_FREE_SLOT"],
                                    data={"unplaced": unplaced})
            if cmd.mode == "APPLY":
                self._move_events(sid, moves)
            return EngineResult(command_id=cmd.command_id, status="OK", reason_codes=["BLOCKS_MOVED_ONCE"],
                                data={"moves": moves, "unplaced": unplaced,
                                      **({"undo": {"command": "CAL.move_back", "moves": moves}}
                                         if cmd.mode == "APPLY" else {})})
        if a["field"] == "affect_tracking":
            on = str(a["value"]).lower() in ("true", "on", "1", "yes")
            if cmd.mode == "APPLY":
                from orchestrator.personalization.tone import set_tracking
                prev = self.state.load(sid).get("affect_tracking", True)
                self.state.update(sid, lambda d: set_tracking(d, on, self.now_iso()))
                return EngineResult(command_id=cmd.command_id, status="OK", reason_codes=["AFFECT_TRACKING_SET"],
                                    data={"undo": {"command": "PREF.update", "field": "affect_tracking",
                                                   "value": prev}})
            return EngineResult(command_id=cmd.command_id, status="OK", reason_codes=["AFFECT_TRACKING_SET"])
        patch = self._pref_patch(a, sid)
        # what the plan already violates with no change: a preference must not be refused for those
        # (persona probe 2026-11-29: "I study best in the early morning" was refused because S1024's plan already
        # broke the minimum-load rule)
        try:
            base = self._violation_keys(self.sandbox(sid, lambda s: s.update_preferences(sid, {},
                                                                                      now=self.now_iso())))
        except Exception:  # noqa: BLE001  no baseline: judge the change on its own, as before
            base = set()
        if cmd.mode == "DRY_RUN":
            out = self.sandbox(sid, lambda s: s.update_preferences(sid, patch, now=self.now_iso()))
            return self._tolerate_preexisting(self._replan_result(cmd, out, True, ["PREF_DRY_RUN"]), out, base)
        prev = self.student(sid).preferences.model_dump(mode="json")
        out = self.tool("recommendation.update_preferences", {"student_id": sid, "patch": patch,
                                                              "now": self.now_iso()})
        res = self._tolerate_preexisting(self._replan_result(cmd, out, False, ["PREF_APPLIED"]), out, base)
        res.data["undo"] = {"command": "PREF.restore", "patch": {k: prev.get(k) for k in patch}}
        return res

    @staticmethod
    def _violation_keys(out: dict[str, Any]) -> set[str]:
        rp = out.get("replan", out) if isinstance(out, dict) else {}
        if rp.get("validation_ok", True):
            return set()
        return {str((v.get("details") or {}).get("rule_id") or v.get("code")) for v in rp.get("validation", [])}

    def _tolerate_preexisting(self, res: EngineResult, out: dict[str, Any], base: set[str]) -> EngineResult:
        """An INFEASIBLE result whose violations were all there before the change is OK for this change; the old
        violations travel as warnings so the reply can mention them without blaming the change."""
        if res.status != "INFEASIBLE" or not base:
            return res
        now = self._violation_keys(out)
        if now and now <= base:
            res.status = "OK"
            res.reason_codes = [c for c in res.reason_codes if c != "VALIDATION_FAILED"] + ["PREEXISTING_VIOLATIONS"]
            res.data["preexisting_violations"] = res.unsat_core
            res.unsat_core = []
        return res


    # -------------------------------------------------- calendar
    def _busy(self, sid: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Events that really block time (all-day non-blackout ACADEMIC terms do not)."""
        out = []
        for e in self.calendar_events(sid, start, end):
            if e.get("status") in ("CANCELLED",) or e.get("busy") == "FREE":
                continue
            if e.get("all_day") and e.get("type") == "ACADEMIC" and "exam" not in e.get("title", "").lower():
                continue
            s, en = parse_dt(e["start"]), parse_dt(e["end"])
            if s < end and en > start:
                out.append(e)
        return out


    def _cal_event(self, cmd: EngineCommand) -> EngineResult:
        sid, a = cmd.student_id, cmd.args
        start, end = parse_dt(str(a["start"])), parse_dt(str(a["end"]))
        if a.get("light_week"):
            # all day and not busy: it takes no time from anything, it only scales the goal hours of that week
            # (the factor exam weeks carry), so there is nothing to clash with
            res = EngineResult(command_id=cmd.command_id, status="OK", diff=PlanDiff(),
                               reason_codes=["LIGHT_WEEK"], data={"n_moved": 0})
            if cmd.mode == "APPLY":
                out = self.tool("calendar.create_event", {
                    "student_id": sid, "type": "MISC", "title": str(a["title"]), "start": start.isoformat(),
                    "end": end.isoformat(), "lock": "FLEXIBLE", "student_requested": True, "all_day": True,
                    "busy": "FREE", "impact": {"goal_hours_factor": float(a.get("factor") or 0.5)}})
                ev = out.get("event") or out
                eid = str(ev.get("event_id") or ev.get("id"))
                res.diff.events_created = [eid]
                res.data.update(undo={"command": "CAL.cancel", "event_id": eid}, event_id=eid)
            return res
        busy = self._busy(sid, start, end)
        hard = [e for e in busy if e.get("lock") == "HARD"]
        blocks = [e for e in busy if e.get("type") == "STUDY_BLOCK"]
        away = bool(a.get("away"))
        # Being away for days is the student's fact, not a booking: a fixed quiz inside the range cannot refuse it.
        # The quiz stays (it is HARD) and the reply names it; only study blocks move out of the range.
        if hard and not away:
            return EngineResult(command_id=cmd.command_id, status="CONFLICT",
                                conflicts=[{"event_ids": [e["event_id"] for e in hard], "kind": "LOCK"}],
                                reason_codes=["HARD_EVENT_OVERLAP"],
                                data={"hard_titles": [e["title"] for e in hard]})
        res = EngineResult(command_id=cmd.command_id, status="OK",
                           diff=PlanDiff(events_moved=[e["event_id"] for e in blocks]),
                           conflicts=[{"event_ids": [e["event_id"]], "kind": "OVERLAP"} for e in blocks],
                           reason_codes=["NO_HARD_CLASH"], data={"n_moved": len(blocks),
                                                                  "still_on": [{"title": e["title"], "start": e["start"]}
                                                                               for e in hard]})
        if cmd.mode == "APPLY":
            ev_args = {"student_id": sid, "type": str(a.get("event_type", "MISC")), "title": str(a["title"]),
                       "start": start.isoformat(), "end": end.isoformat(), "lock": "FLEXIBLE", "student_requested": True}
            if away:
                ev_args.update(all_day=True, busy="BUSY")
            if a.get("rrule"):  # a weekly commitment (N1): busy on every occurrence, so study is planned around it
                ev_args["rrule"] = str(a["rrule"])
            out = self.tool("calendar.create_event", ev_args)
            ev = out.get("event") or out
            eid = ev.get("event_id") or ev.get("id")
            res.diff.events_created = [str(eid)]
            res.new_versions = [{"entity": "calendar_event", "id": str(eid), "version": ev.get("version", 1)}]
            res.data["undo"] = {"command": "CAL.cancel", "event_id": str(eid)}
            res.data["event_id"] = str(eid)
        return res


    def cancel_event(self, sid: str, event_id: str, reason: str = "undo") -> None:
        self.tool("calendar.cancel_event", {"student_id": sid, "event_id": event_id, "reason": reason,
                                            "student_requested": True})

    def free_slot(self, sid: str, day: date, minutes: int, tz: timezone) -> Optional[tuple[datetime, datetime]]:
        """First slot of ``minutes`` inside the student's study windows that day (own calculation, because the
        calendar's free_slots counts the all-day semester event as busy; see collaborate.md)."""
        prefs = self.student(sid).preferences
        wins = [w for w in prefs.study_windows if day.weekday() in w.days] or [None]
        for w in wins:
            s_t, e_t = (w.start, w.end) if w else ("09:00", "21:00")
            s = datetime.combine(day, datetime.strptime(s_t, "%H:%M").time(), tz)
            e = datetime.combine(day, datetime.strptime(e_t, "%H:%M").time(), tz)
            busy = sorted(self._busy(sid, s, e), key=lambda x: x["start"])
            cur = s
            for b in busy:
                bs, be = parse_dt(b["start"]), parse_dt(b["end"])
                if b.get("type") == "STUDY_BLOCK":
                    continue  # planner blocks are FLEXIBLE: the replan moves them
                if (bs - cur).total_seconds() >= minutes * 60:
                    return cur, cur + timedelta(minutes=minutes)
                cur = max(cur, be)
            if (e - cur).total_seconds() >= minutes * 60:
                return cur, cur + timedelta(minutes=minutes)
        return None

    def _assess_schedule(self, cmd: EngineCommand) -> EngineResult:
        sid, a = cmd.student_id, cmd.args
        if not a.get("date"):
            # a booking with no day (a follow-up card's "Yes, book it" carries topics only) crashed the engine with
            # KeyError 'date' (CHE_MBA_Y1); it is a missing input, said as such
            return EngineResult(command_id=cmd.command_id, status="INFEASIBLE", reason_codes=["DATE_MISSING"])
        day = date.fromisoformat(str(a["date"]))
        minutes = int(a.get("length_min") or self.state.load(sid)["assessment_settings"].get("session_minutes", 30))
        tz = self.clock().tzinfo or timezone.utc
        topics = list(a.get("topic_ids") or [])  # type: ignore[arg-type]
        day_s = datetime.combine(day, datetime.min.time(), tz)
        same_day = [e for e in self.calendar_events(sid, day_s, day_s + timedelta(days=1), ["ASSESSMENT"])
                    if e.get("status") != "CANCELLED"]
        # the student's own bookings: created_by is STUDENT for every student_requested write (the calendar router
        # stores source=AGENT for anything that comes through the agent tools, so source alone misses them)
        student_booked = [e for e in same_day if e.get("source") in ("USER", "STUDENT", "ORCHESTRATOR")
                          or e.get("created_by") == "STUDENT"]
        if student_booked:
            return EngineResult(command_id=cmd.command_id, status="CONFLICT", reason_codes=["ONE_TEST_PER_DAY"],
                                conflicts=[{"event_ids": [e["event_id"] for e in student_booked], "kind": "OVERLAP"}])
        slot = None
        asked_busy = False
        if a.get("time"):  # the student named a time: book exactly that if nothing busy overlaps it
            hh, mm = str(a["time"]).split(":")[:2]
            st = datetime.combine(day, datetime.min.time(), tz).replace(hour=int(hh), minute=int(mm))
            en = st + timedelta(minutes=minutes)
            busy = [e for e in self.calendar_events(sid, st - timedelta(hours=12), en + timedelta(hours=12))
                    if e.get("status") not in ("CANCELLED", "DONE", "MISSED") and e.get("busy", "BUSY") == "BUSY"
                    and not e.get("all_day") and parse_dt(e["start"]) < en and st < parse_dt(e["end"])]
            if st > self.clock() and not busy:
                slot = (st, en)
            else:
                asked_busy = True
        if slot is None:
            slot = self.free_slot(sid, day, minutes, tz)
        if slot is None:
            nxt = None
            for k in (1, 2):
                nxt = self.free_slot(sid, day + timedelta(days=k), minutes, tz)
                if nxt:
                    break
            return EngineResult(command_id=cmd.command_id, status="CONFLICT", reason_codes=["NO_FREE_SLOT"],
                                options=[{"option_id": "next_free", "label_template": "next free slot",
                                          "diff": {}, "start": nxt[0].isoformat()}] if nxt else [])
        checklist = self.state.load(sid)["checklist"]
        mastery = self.student(sid).mastery
        def not_started(t: str) -> bool:
            m = mastery.topics.get(t)
            return checklist.get(t) is None and (m is None or (m.p_mastery == 0 and not m.in_progress))

        test_out = all(not_started(t) for t in topics)
        engine_sessions = [e["event_id"] for e in same_day if e not in student_booked]
        res = EngineResult(command_id=cmd.command_id, status="OK",
                           diff=PlanDiff(events_cancelled=engine_sessions),
                           reason_codes=["SLOT_FOUND"] + (["REQUESTED_TIME_BUSY"] if asked_busy else []) +
                                        (["TEST_OUT"] if test_out else []) +
                                        (["ENGINE_SESSION_DROPPED"] if engine_sessions else []),
                           data={"start": slot[0].isoformat(), "end": slot[1].isoformat(), "minutes": minutes,
                                 "mode": "TEST_OUT" if test_out else "CHECK", "topic_ids": topics})
        if cmd.mode == "APPLY":
            titles = ", ".join(self.kb.topic_label(t) for t in topics)
            out = self.tool("calendar.create_event", {
                "student_id": sid, "type": "ASSESSMENT", "title": f"Test: {titles}", "start": slot[0].isoformat(),
                "end": slot[1].isoformat(), "lock": "FLEXIBLE", "student_requested": True})
            ev = out.get("event") or out
            eid = str(ev.get("event_id") or ev.get("id"))
            for e in engine_sessions:
                try:
                    self.cancel_event(sid, e, "one test per day: student booked their own")
                except EngineError:
                    pass
            res.diff.events_created = [eid]
            res.new_versions = [{"entity": "calendar_event", "id": eid, "version": ev.get("version", 1)}]
            res.data.update(event_id=eid, undo={"command": "CAL.cancel", "event_id": eid})
        return res

    def prepare_test(self, sid: str, event_id: str, topic_ids: list[str], mode: Optional[str],
                     minutes: int) -> dict[str, Any]:
        """Build the booked test from the student's latest signals: the skills its topics teach (the assessment
        engine tests the recommender's own skills, D33), a blueprint, and question generation (a background job).
        Returns the job id, or why nothing could be prepared; the reminder only claims preparation when a job
        started."""
        skills = sorted({x.skill_id for t in topic_ids if t in self.kb.topics for x in self.kb.topics[t].teaches})
        if not skills:
            return {"reason": "NO_ASSESSMENT_SKILL"}
        if not (self.has_tool("assessment.build_blueprint") and self.has_tool("assessment.generate_items")):
            return {"reason": "NO_ASSESSMENT_ENGINE"}
        aid = self.state.load(sid).get("assessment_student_id") or sid
        kind = "warmup" if mode == "TEST_OUT" else "check_level"  # a first look vs a level check
        try:
            bp = self.tool("assessment.build_blueprint", {"student_id": aid, "assessment_type": kind,
                                                          "skills": skills})
            slots = bp.get("slots") or []
            if not slots:
                return {"reason": "EMPTY_BLUEPRINT", "skills": skills}
            job = self.tool("assessment.generate_items", {"student_id": aid, "slots": slots})
        except EngineError as e:  # not registered there, no LLM configured, ...
            return {"reason": str(e)[:160], "skills": skills}
        rec = {"job_id": job.get("job_id"), "assessment_student_id": aid, "assessment_type": kind, "skills": skills,
               "n_slots": len(slots), "at": self.now_iso(), "minutes": minutes}
        self.state.update(sid, lambda d: d.setdefault("test_prep", {}).__setitem__(event_id, rec))
        return rec


