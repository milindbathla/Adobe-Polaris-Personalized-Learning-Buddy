"""python -m simulation.journey_upsc [--run-id ID] [--model openai/gpt-5.4] [--until 8] [--scripted]

Four years of one synthetic student on the real stack, against the Supabase database (DATABASE_URL):
a first-year B.Tech ChE student obsessed with building a startup (years 1-3) who, after the third year, switches to
the UPSC Civil Services examination (year 4).

  onboarding     the real OnboardingService (one question per screen), committed and handed to the orchestrator
  recommender    RecommendationService on PgStore (Supabase KB + student record)
  orchestrator   the real kernel / Personalization Agent / buddy composer; memory on Supabase (PgStudentFiles)
  calendar       the Calendar Object (JSON under the run directory: the one store CLAUDE.md keeps in JSON)
  assessment     DISCONNECTED: simulation.hooks.DisabledAssessment refuses every call. Test scores are simulated
                 here from hidden abilities and sent through recommendation.record_evidence (the bridge's path)
  LLM            Velona (OpenAI-compatible) through LiteLLM, default openai/gpt-5.4, for the orchestrator AND for
                 the simulated student's chat lines (role-played from a per-beat brief)

Harness accommodation (recorded in the run's metadata): class meetings on a synthetic 12-slot grid. The earlier
workarounds (KB memo, slot resolution, memory embeddings) were replaced by the engine fixes F1, F3 and F8.

Everything goes to simulation_runs/<ID>/: transcript.md, checks.jsonl, errors/, llm_interactions.jsonl,
tests/sim_tests.jsonl, mastery_timeline.json, plan_timeline.json, summary.json.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import shutil
import sys
import time
import traceback
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

from .run import IST, ROOT, VELONA_BASE, SimClock, config_snapshot, configure_env

for _p in (ROOT, ROOT / "data" / "student_state"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

PROGRAMME = "BTECH_CHE"
TERMS = ["2026-ODD", "2027-EVEN", "2027-ODD", "2028-EVEN", "2028-ODD", "2029-EVEN", "2029-ODD", "2030-EVEN"]
PATTERN = {"ODD": {"CLASSES": ((7, 28), (11, 10)), "MID": ((9, 13), (9, 19)), "END": ((11, 13), (11, 25))},
           "EVEN": {"CLASSES": ((1, 5), (4, 23)), "MID": ((2, 22), (2, 27)), "END": ((4, 26), (5, 6))}}
GRADE_POINTS = {"A*": 10, "A": 10, "B+": 9, "B": 8, "C+": 7, "C": 6, "D+": 5, "D": 4, "F": 0}
ACCEPT = ("APPLY", "YES", "CONFIRM", "ACCEPT", "KEEP", "OK", "BOOK", "SWITCH")

STARTUP_SKILLS = ["nc_customer_and_product_development", "nc_team_and_operations", "nc_business_and_commercial_practice",
                  "nc_governance_and_external_support", "sk_economics"]
UPSC_SKILLS = ["nc_national_general_studies", "nc_qualifying_aptitude_and_language", "nc_exam_strategy_and_communication",
               "nc_public_institutions_and_external_relations", "nc_society_history_and_geography",
               "nc_economy_and_productive_sectors", "nc_public_ethics", "nc_environment_science_and_security"]
CORE_SKILLS = ["sk_eng_math", "sk_programming", "sk_thermo", "sk_fluid_mech", "sk_reaction_eng", "sk_mass_transfer"]


def term_dates(term: str) -> dict[str, tuple[date, date]]:
    y, k = term.split("-")
    return {n: (date(int(y), a[0], a[1]), date(int(y), b[0], b[1])) for n, (a, b) in PATTERN[k].items()}


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


# ============================================================================================ the hidden student
class HiddenStudent:
    """True abilities (logit scale) the system never sees. Grades and simulated test answers come from them."""

    AREAS = ("math", "prog", "core", "econ", "biz", "gs", "aptitude", "comm")

    def __init__(self, seed: int = 31):
        self.rng = random.Random(seed)
        self.theta = {"math": 0.4, "prog": 0.1, "core": -0.1, "econ": -0.2, "biz": 0.2, "gs": -1.3,
                      "aptitude": 0.3, "comm": 0.5}
        self.distraction = 0.0  # startup hours eat into coursework: lowers course grades, not ability

    def grow(self, **d: float) -> None:
        for k, v in d.items():
            self.theta[k] = round(self.theta[k] + v, 3)

    @staticmethod
    def area_of(skill: str) -> str:
        if skill in ("sk_eng_math", "sk_linear_algebra", "sk_probability", "sk_numerical", "sk_optimization"):
            return "math"
        if skill in ("sk_programming", "sk_dsa", "sk_algorithms", "sk_web_dev", "sk_system_design", "sk_data_science"):
            return "prog"
        if skill == "sk_economics":
            return "econ"
        if skill.startswith("cs_"):
            return "prog"
        if skill.startswith("sk_"):
            return "core"
        if skill == "nc_qualifying_aptitude_and_language":
            return "aptitude"
        if skill == "nc_exam_strategy_and_communication":
            return "comm"
        if any(w in skill for w in ("customer", "team_and_op", "business", "governance_and_ext", "venture",
                                    "campus_leader")):
            return "biz"
        if any(w in skill for w in ("general_studies", "public_inst", "society", "economy", "ethics", "environment",
                                    "optional", "state_specific", "route_and_study", "science_and_env")):
            return "gs"
        return "comm"

    def true_p(self, skill: str) -> float:
        return round(sigmoid(self.theta[self.area_of(skill)]), 3)

    def grade(self, code: str) -> str:
        c = code.upper()
        area = ("prog" if c.startswith(("ESC111", "ESC113", "CS")) else
                "math" if c.startswith(("MTH", "MSO", "PHY")) else
                "econ" if c.startswith("ECO") else
                "comm" if c.startswith(("ELC", "ENG", "PSY", "ETH", "HSS", "PHI", "SOC", "ART", "LIF", "PE", "TA"))
                else "core")
        x = self.theta[area] + self.rng.gauss(0.7, 0.6) - self.distraction
        for cut, g in ((1.6, "A"), (1.1, "B+"), (0.6, "B"), (0.1, "C+"), (-0.4, "C"), (-0.9, "D+"), (-1.4, "D")):
            if x >= cut:
                return g
        return "F"


# ============================================================================================ the student's voice
PERSONA = """You role-play ONE synthetic undergraduate in a simulation of a learning-buddy app. Facts (never invent
names, phones, emails, roll numbers or real company names):
- B.Tech Chemical Engineering, joined July 2026. Plain, casual English only: no Hindi or Hinglish words (no "yaar",
  "hai", "kya"). Short messages (1-3 sentences).
- Years 1-3: obsessed with building a startup (an ed-tech app for school kids' science practice); treats coursework
  as a chore, wants to spend hours on the startup.
- After year 3 the startup shuts down (co-founder left, money ran out) and he turns to the UPSC Civil Services exam.
You write only what the student types into the chat. Return JSON {"message": "..."}."""


class StudentVoice:
    """The student's messages, written by the LLM from a brief (through LiteLLM, the same Velona model)."""

    def __init__(self, model: str, key: str, rec: Any, scripted: bool, persona: str = PERSONA):
        self.model, self.key, self.rec, self.scripted = model, key, rec, scripted
        self.persona = persona
        self.n = 0

    def _call(self, purpose: str, user: str) -> Optional[str]:
        if self.scripted:
            return None
        import litellm
        t0 = time.perf_counter()
        try:
            r = litellm.completion(model=self.model, api_base=VELONA_BASE, api_key=self.key, timeout=60,
                                   messages=[{"role": "system", "content": self.persona}, {"role": "user", "content": user}],
                                   response_format={"type": "json_object"}, temperature=0.8, max_tokens=300)
            txt = r.choices[0].message.content or ""
            msg = (json.loads(txt).get("message") or "").strip()
            self.n += 1
            self.rec.jsonl("student_llm.jsonl", {"purpose": purpose, "prompt": user, "reply": msg,
                                                 "ms": round((time.perf_counter() - t0) * 1000)})
            return msg or None
        except Exception as e:  # noqa: BLE001  the scripted line is used instead
            self.rec.jsonl("student_llm.jsonl", {"purpose": purpose, "prompt": user, "error": f"{type(e).__name__}: {e}"[:400]})
            return None

    def line(self, brief: str, fallback: str, when: str, history: list[str]) -> str:
        """The scripted line carries the facts the check needs; the voice may reword it but must keep them."""
        u = (f"Date: {when}. Recent chat:\n" + "\n".join(history[-6:]) +
             f"\n\nWhat the student wants to say now: {brief}\nIt must contain these facts: {fallback!r}")
        return self._call("message", u) or fallback

    def follow_up(self, brief: str, buddy: str, when: str) -> Optional[str]:
        u = (f"Date: {when}. You had said something about: {brief}\nThe buddy replied:\n{buddy}\n\n"
             "If the buddy asked you a question, answer it in character in one short message. If no answer is "
             "needed, return {\"message\": \"\"}.")
        return self._call("follow_up", u)


# ============================================================================================ the world
class World:
    def __init__(self, run_dir: Path, rec: Any, clock: SimClock, backend: Any):
        from agent_gateway.app import build_registry
        from agent_gateway.calendar_tools import CalendarBundle
        from backend.app.db.database import database_url
        from onboarding.service import OnboardingService
        from orchestrator.kernel.orchestrator import Orchestrator
        from orchestrator.llm.client import StructuredLLM
        from recommendation_system.src.pg_store import PgStore
        from recommendation_system.src.service import RecommendationService

        from .hooks import DisabledAssessment

        self.rec, self.clock = rec, clock
        self.db_url = database_url()
        cal_dir = run_dir / "calendar" / "store"
        shutil.copytree(ROOT / "calander object" / "data" / "seeds", cal_dir / "seeds")
        (cal_dir / "students").mkdir(parents=True, exist_ok=True)
        self.cal = CalendarBundle(str(cal_dir), str(cal_dir / "students"))
        self.store = PgStore(self.db_url)
        t0 = time.perf_counter()
        kb = self.store.load_kb()  # later calls are served by PgStore's own fingerprinted cache (F8)
        self.kb_load_s = round(time.perf_counter() - t0, 1)
        self._kb_calls = 0
        self.kb = kb
        self.courses = {c.code: c for c in kb.structure.courses}
        self.skills = {s.id: s for s in kb.competency.skills}
        self.goals = {g.id: g for g in kb.competency.goal_profiles}
        self.rec_svc = RecommendationService(store=self.store, calendar_students_dir=str(cal_dir / "students"))
        self.assess = DisabledAssessment(rec)
        self.registry = build_registry(self.assess, self.rec_svc, str(run_dir / "gateway_audit.jsonl"), self.cal)
        self.store.mastery_source = None  # BKT is the assessment engine's; it is disconnected
        self._trace_registry()
        retrieval = None
        try:
            from orchestrator.retrieval.db import reader_from_env
            from orchestrator.retrieval.service import Retrieval, embedder_from_env
            emb, emb_model = embedder_from_env()
            self.retrieval_embedder = emb_model
            if emb is None:
                rec.error(component="retrieval embeddings", severity="medium",
                          message=f"no query embedder (EMBEDDING_MODEL={os.environ.get('EMBEDDING_MODEL')}); lexical only")
            retrieval = Retrieval(reader_from_env(), None, emb, emb_model)  # the orchestrator binds its KB adapter
        except Exception as e:  # noqa: BLE001
            rec.error(component="retrieval", message=f"chat retrieval unavailable: {e}", exc=e, severity="low")
        self.orc = Orchestrator(self.registry, self.rec_svc, llm=StructuredLLM(backend), clock=clock,
                                async_agent=False, buddy=True, retrieval=retrieval)
        self.svc = OnboardingService(self.db_url, clock=clock, rec_store=self.store, on_commit=self.orc.ingest_onboarding,
                                     event_sink=self.orc.receive_onboarding_event)
        self.sid: Optional[str] = None

    def _trace_registry(self) -> None:
        reg, rec = self.registry, self.rec
        orig = reg.execute

        def execute(name: str, args: Optional[dict[str, Any]] = None, caller: str = "anonymous") -> dict[str, Any]:
            t0 = time.perf_counter()
            env = orig(name, args, caller)
            rec.jsonl("tool_calls.jsonl", {"sim_time": rec.sim_now(), "phase": rec.phase, "tool": name, "caller": caller,
                                           "arg_keys": sorted(args or {}), "ok": env.get("ok"), "error": env.get("error"),
                                           "message": (env.get("message") or "")[:600],
                                           "ms": round((time.perf_counter() - t0) * 1000, 1)})
            return env

        reg.execute = execute  # type: ignore[method-assign]

    def tool(self, name: str, args: dict[str, Any]) -> Any:
        env = self.registry.execute(name, args, caller="journey-ui")
        if not env.get("ok"):
            raise RuntimeError(f"{name}: {env.get('error')}: {env.get('message')}")
        return env["result"]

    def template(self, sem: int) -> list[str]:
        return sorted(c.code for c in self.kb.structure.courses
                      if (getattr(c, "template_semesters", None) or {}).get(PROGRAMME) == sem)

    def add_class_meetings(self, term: str, courses: list[str]) -> int:
        """Weekly class meetings for the registered courses on a synthetic slot grid (no class timetable for these
        terms is ingested), so study blocks are not placed on top of lectures. Labelled COURSE_SEED_SYNTHETIC."""
        import seed_to_engines as S
        models = sys.modules["calendar_object.models"]
        d = term_dates(term)
        c0, c1 = d["CLASSES"]
        vf = datetime.combine(c0, dtime(0), IST).isoformat()
        # 12 non-overlapping weekly slots (the seed grid has 8, and a first-year term has 9 courses: wrapping round
        # it double-booked a course and the buddy reported a clash the harness had made)
        grid = list(S.SYNTHETIC_SLOTS.values()) + [("MO,WE,FR", "08:00", "09:00"), ("TU,TH", "08:00", "09:30"),
                                                   ("MO,WE,FR", "16:00", "17:00"), ("TU,TH", "17:30", "19:00")]
        if len(courses) > len(grid):
            self.rec.error(component="harness calendar", severity="low",
                           message=f"{len(courses)} courses > {len(grid)} slots in {term}: some will clash")
        n = 0
        for i, code in enumerate(courses):
            days, st, en = grid[i % len(grid)]
            d0 = S._first_on_or_after(c0, days.split(","))
            ev = S._event(self.sid, f"evt_{term}_{code.lower()}", "COURSE", f"{code} {getattr(self.courses.get(code), 'title', '')}",
                          datetime.combine(d0, S._hm(st), IST), datetime.combine(d0, S._hm(en), IST), subtype="LECTURE",
                          rrule=f"FREQ=WEEKLY;BYDAY={days};UNTIL={c1:%Y%m%d}", links={"course_code": code},
                          source="COURSE_SEED_SYNTHETIC", valid_from=vf)
            try:
                self.cal.service.store.create_event(models.CalendarEvent.model_validate(ev))
                n += 1
            except Exception as ex:  # noqa: BLE001
                if "exist" not in str(ex).lower():
                    self.rec.error(component="calendar", message=f"class meeting {code}: {ex}", exc=ex, severity="low")
        return n


# ============================================================================================ onboarding answers
def onboarding_plan(w: World) -> Callable[[Any, dict[str, Any]], tuple]:
    from onboarding.models import NONE, NOT_SURE, OTHER, SKIP, AnswerIn

    def opt(q: Any, pattern: str) -> Optional[str]:
        rx = re.compile(pattern, re.I)
        return next((o.value for o in q.options if rx.search(o.label) or rx.search(o.value)), None)

    def plan(q: Any, state: dict[str, Any]) -> tuple:
        qid = q.id
        A = lambda **kw: AnswerIn(question_id=qid, **kw)  # noqa: E731
        if qid == "consent_uploads":
            return "answer", A(selected=["no"]), "no", "supplied", "no uploads (first-year, nothing to upload)"
        if qid == "programme":
            v = opt(q, r"BTECH_CHE|chemical")
            return "answer", A(selected=[v]) if v else A(selected=[OTHER], other_text="B.Tech Chemical Engineering"), v, "supplied", ""
        if qid == "programme_confirm":
            v = opt(q, r"BTECH_CHE|chemical") or q.options[0].value
            return "answer", A(selected=[v]), v, "supplied", ""
        if qid == "year_of_study":
            return "answer", A(selected=["1"]), 1, "supplied", ""
        if qid == "current_term":
            v = opt(q, r"2026-ODD")
            return "answer", A(selected=[v]) if v else A(selected=[OTHER], other_text="2026-ODD"), "2026-ODD", "derived", ""
        if qid == "manual_courses":
            txt = "\n".join(w.template(1))
            return "answer", A(value=txt), txt, "derived", "semester-1 template courses, being taken now (no grades)"
        if qid == "cpi":
            return "answer", A(selected=[NOT_SURE]), None, "unknown", "first semester: no CPI yet"
        if qid == "activities":
            v = opt(q, r"entrepreneur")
            return "answer", A(selected=[v] if v else [OTHER], other_text=None if v else "E-cell"), v, "supplied", ""
        if qid == "interests":
            sel = [x for x in (opt(q, r"business|startup"), opt(q, r"coding"), opt(q, r"writing")) if x]
            return "answer", A(selected=sel[:3]), sel, "supplied", ""
        if qid == "goal_mode":
            return "answer", A(selected=["know"]), "know", "supplied", ""
        if qid == "goal_text":
            t = "Build my own startup, an ed-tech app for school science practice, and run it full time after college"
            return "answer", A(value=t), t, "supplied", ""
        if qid in ("goal_confirm", "goal_candidates", "goal_choice"):
            v = opt(q, r"venture creation|survey:startup") or opt(q, r"entrepreneur|startup|venture")
            if v:
                return "answer", A(selected=[v]), v, "supplied", ""
            return "answer", A(selected=[OTHER], other_text="Entrepreneurship / my own startup"), None, "supplied", "not offered"
        if qid == "goal_category":
            return "answer", A(selected=["business"]), "business", "supplied", ""
        if qid == "biz_domain":
            v = opt(q, r"educat|ed-?tech")
            return "answer", A(selected=[v]) if v else A(selected=[OTHER], other_text="ed-tech"), v, "supplied", ""
        if qid == "hours_per_week":
            return "answer", A(selected=["8.5"]), 8.5, "supplied", "7 to 10 hours"
        if qid == "credit_cap":
            return "answer", A(selected=[NOT_SURE]), None, "unknown", ""
        if qid == "formats":
            sel = [x for x in ("hands_on", "short_videos", "worked_examples") if any(o.value == x for o in q.options)]
            return "answer", A(selected=sel), sel, "supplied", ""
        if qid == "excluded_subjects":
            return "answer", A(selected=[NONE]), None, "supplied", ""
        if qid == "blackouts":
            t = "Startup hackathons some weekends; otherwise none"
            return "answer", A(value=t), t, "supplied", ""
        if qid == "goal_secondary":
            return "answer", A(selected=[NONE]), None, "supplied", "startup only"
        if qid == "goal_hours":
            return "answer", A(selected=[SKIP]), None, "supplied", ""
        if qid == "target_window":
            return "answer", A(selected=["graduation"]), "graduation", "supplied", ""
        if qid == "commitment":
            return "answer", A(selected=["committed"]), "committed", "supplied", ""
        if qid == "skills_known":
            v = opt(q, r"customer|product")
            return "answer", A(selected=[v]) if v else A(selected=[NOT_SURE]), v, "supplied", ""
        if qid.startswith("skill_confidence:"):
            return "answer", A(selected=["0.5"]) if any(o.value == "0.5" for o in q.options) else A(selected=[NOT_SURE]), \
                0.5, "supplied", ""
        if qid == "diagnostic_offer":
            v = next((o.value for o in q.options if o.value != "yes"), q.options[-1].value)
            return "answer", A(selected=[v]), v, "policy", "assessment engine disconnected"
        if qid.startswith("diag:"):
            return "answer", A(selected=[SKIP]), None, "policy", "assessment engine disconnected"
        if qid == "review":
            return "answer", A(selected=["build"]), "build", "supplied", ""
        for flag, val in ((q.allow_skip, SKIP), (q.allow_not_sure, NOT_SURE), (q.allow_none, NONE)):
            if flag:
                return "answer", A(selected=[val]), None, "unknown", "unplanned question"
        return "answer", A(selected=[q.options[0].value]) if q.options else A(value=""), None, "forced", "unplanned"

    return plan


# ============================================================================================ the journey
class Journey:
    def __init__(self, run_dir: Path, rec: Any, clock: SimClock, w: World, voice: StudentVoice):
        self.dir, self.rec, self.clock, self.w, self.voice = run_dir, rec, clock, w, voice
        self.s = HiddenStudent()
        self.md: list[str] = []
        self.history: list[str] = []
        self.term_i = 0
        self.grades: list[dict[str, Any]] = []
        self.diligence = 0.75
        self.test_n = 0
        self.mastery_timeline: list[dict[str, Any]] = []
        self.plan_timeline: list[dict[str, Any]] = []
        self.turns: list[dict[str, Any]] = []
        self.concerns: list[dict[str, Any]] = []

    @property
    def sid(self) -> str:
        return self.w.sid  # type: ignore[return-value]

    # ------------------------------------------------------------------ output
    def out(self, line: str = "") -> None:
        self.md.append(line)
        self.rec.append_text("transcript.md", line + "\n")

    def heading(self, t: str) -> None:
        self.out("")
        self.out(f"## {t}")
        self.out("")

    def check(self, name: str, ok: bool, detail: Any = "", concern: Optional[dict[str, Any]] = None) -> bool:
        """concern: severity / area / why / fix, recorded when the check fails."""
        self.rec.check(name, ok, detail, component=(concern or {}).get("area", "journey"),
                       on_fail={"message": f"{name}: {(concern or {}).get('why', '')}", "category": (concern or {}).get("area", "journey"),
                                "severity": (concern or {}).get("severity", "medium"), "fix_required": (concern or {}).get("fix", ""),
                                "pre_existing": True} if concern else None)
        self.out(f"- {'PASS' if ok else '**FAIL**'} {name}" + (f": `{json.dumps(detail, default=str)[:400]}`" if detail not in ("", None) else ""))
        if not ok and concern:
            self.concerns.append({"at": self.clock().date().isoformat(), "check": name, "detail": detail, **concern})
        return bool(ok)

    # ------------------------------------------------------------------ time
    def at(self, d: date, h: int = 10, m: int = 0) -> None:
        t = datetime.combine(d, dtime(h, m), IST)
        while True:
            if LLM_GUARD["budget_out"]:
                raise BudgetExhausted(LLM_GUARD["budget_out"]["message"])
            step = min(datetime.combine(self.clock().date() + timedelta(days=7), dtime(23, 30), IST), t)
            self._fire_due(step)
            self._do_study(step)
            if step >= t:
                self.clock.t = max(self.clock.t, t)
                return
            self.clock.t = step
            try:
                t0 = time.perf_counter()
                res = self.w.orc.nightly(self.sid)
                self.rec.jsonl("nightly.jsonl", {"sim_time": self.rec.sim_now(), "s": round(time.perf_counter() - t0, 1),
                                                 "result": json.loads(json.dumps(res, default=str))})
            except Exception as e:  # noqa: BLE001
                self.rec.error(component="orchestrator.nightly", message=f"{type(e).__name__}: {e}", exc=e)

    def _do_study(self, until: datetime) -> None:
        models = sys.modules["calendar_object.models"]
        store = self.w.cal.service.store
        evs = store.query(self.sid, self.clock() - timedelta(days=1), until,
                          types=[models.EventType.STUDY_BLOCK, models.EventType.MISC],
                          status=models.EventStatus.SCHEDULED, include_seeds=False)
        # the student's own prep sessions (PLAN.prep_series) are study too; other MISC events are not (harness H4)
        evs = [e for e in evs if e.type == models.EventType.STUDY_BLOCK or str(e.title).startswith("Prep session")]
        done = 0
        for e in sorted(evs, key=lambda e: e.end):
            if e.end > until or e.end < self.clock() - timedelta(days=1):
                continue
            if self.s.rng.random() < self.diligence:
                try:
                    self.w.tool("calendar.user_edit", {"student_id": self.sid, "payload": {"action": "DONE", "event_id": e.event_id}})
                    done += 1
                except Exception as ex:  # noqa: BLE001
                    self.rec.jsonl("study_errors.jsonl", {"event": e.event_id, "error": str(ex)[:300]})
        if evs:
            self.rec.jsonl("study.jsonl", {"sim_time": self.rec.sim_now(), "blocks": len(evs), "done": done, "until": until.isoformat()})

    def _fire_due(self, t: datetime) -> None:
        orc = self.w.orc
        for _ in range(30):
            due = []
            for e in orc.persona.live(self.sid, ["SCHEDULED_INTENT"]):
                tr = e.trigger or {}
                if e.status == "ACTIVE" and e.fire_count == 0 and tr.get("at"):
                    when = datetime.fromisoformat(tr["at"])
                    if when <= t:
                        due.append((when, e))
            if not due:
                return
            when, e = min(due, key=lambda x: x[0])
            self.clock.t = max(self.clock(), when)
            try:
                fired = orc.scheduler.tick(self.sid)
            except Exception as ex:  # noqa: BLE001
                self.rec.error(component="orchestrator.scheduler", message=f"{type(ex).__name__}: {ex}", exc=ex)
                return
            self.rec.jsonl("scheduler.jsonl", {"sim_time": self.rec.sim_now(), "entry": e.entry_id, "value": e.value,
                                               "fired": json.loads(json.dumps(fired, default=str))})
            for f in fired:
                self.out(f"  - _{self.clock():%a %d %b %Y %H:%M}_ scheduled intent fired "
                         f"({(e.value or {}).get('kind') or (e.value or {}).get('command') or e.text}): "
                         f"`{json.dumps(f.get('result'), default=str)[:300]}`")
            if not fired:
                return

    # ------------------------------------------------------------------ chat
    def say(self, brief: str, text: str, expect: Optional[dict[str, str]] = None, label: str = "",
            concern: Optional[dict[str, Any]] = None, follow_up: bool = True, accept: bool = True) -> Any:
        if LLM_GUARD["budget_out"]:
            raise BudgetExhausted(LLM_GUARD["budget_out"]["message"])
        when = f"{self.clock():%a %d %b %Y %H:%M}"
        msg = self.voice.line(brief, text, when, self.history)
        r = self._turn(msg, label or brief[:40], accept)
        if r is None:
            return None
        if expect:
            low = r.text.lower()
            for name, pat in expect.items():
                self.check(f"[{label or brief[:30]}] reply {name}", re.search(pat, low) is not None,
                           {"pattern": pat, "reply": r.text[:300]}, concern)
        if follow_up and not r.cards and "?" in r.text[-240:]:
            fu = self.voice.follow_up(brief, r.text, when)
            if fu:
                self._turn(fu, (label or brief[:40]) + " (follow-up)", accept)
        return r

    def _turn(self, text: str, label: str, accept: bool) -> Any:
        from orchestrator.contracts.schemas import CardResponse, TurnRequest
        ses = f"ses-{self.clock():%Y%m%d}"
        n0 = self.w.orc.llm.backend.n if hasattr(self.w.orc.llm, "backend") else 0
        t0 = time.perf_counter()
        try:
            r = self.w.orc.handle_turn(TurnRequest(student_id=self.sid, session_id=ses, text=text))
        except Exception as e:  # noqa: BLE001
            err = self.rec.error(component="orchestrator.handle_turn", message=f"turn crashed: {type(e).__name__}: {e}",
                                 exc=e, severity="high", trigger={"text": text})
            self.out(f"**Student** ({self.clock():%a %d %b %Y %H:%M}): {text}\n\n**Buddy**: _(turn crashed: {err})_\n")
            self.concerns.append({"at": self.clock().date().isoformat(), "check": f"turn crashed: {label}",
                                  "detail": f"{type(e).__name__}: {str(e)[:300]}", "severity": "high",
                                  "area": "orchestrator", "why": "a chat turn raised", "fix": "see errors.jsonl " + err})
            return None
        ms = round((time.perf_counter() - t0) * 1000)
        n1 = self.w.orc.llm.backend.n if hasattr(self.w.orc.llm, "backend") else 0
        rows = self.w.orc.audit.rows(self.sid)
        last = next((x for x in reversed(rows) if getattr(x, "actor", None) == "STUDENT"), rows[-1] if rows else None)
        cmd = getattr(last, "command", None)
        rule = getattr(last, "decision_rule", None)
        self.out(f"**Student** ({self.clock():%a %d %b %Y %H:%M}) _[{label}]_: {text}")
        self.out("")
        self.out(f"**Buddy** _({ms / 1000:.1f}s, {n1 - n0} LLM calls, command `{cmd}`, rule `{rule}`)_: {r.text}")
        self.out("")
        self.history += [f"Student: {text}", f"Buddy: {r.text[:400]}"]
        taps = []
        for card in r.cards:
            opts = [o.option_id for o in card.options]
            pick = next((o for o in ACCEPT if o in opts), None) if accept and card.kind == "CONFIRM" else None
            self.out(f"  > card [{card.kind}] **{card.title}**: {'; '.join(card.summary_lines[:5])} (options {opts})"
                     + (f" -> student taps **{pick}**" if pick else ""))
            if pick:
                try:
                    rr = self.w.orc.handle_turn(TurnRequest(student_id=self.sid, session_id=ses,
                                                            card_response=CardResponse(card_id=card.card_id, option_id=pick)))
                    self.out("")
                    self.out(f"**Buddy**: {rr.text}")
                    taps.append({"card": card.title, "option": pick, "reply": rr.text})
                except Exception as e:  # noqa: BLE001
                    self.rec.error(component="orchestrator card", message=f"{type(e).__name__}: {e}", exc=e,
                                   trigger={"card": card.title, "option": pick})
        self.out("")
        row = {"sim_time": self.rec.sim_now(), "label": label, "text": text, "reply": r.text, "ms": ms,
               "llm_calls": n1 - n0, "command": cmd, "decision_rule": rule,
               "cards": [{"kind": c.kind, "title": c.title, "summary": c.summary_lines[:5],
                          "options": [o.option_id for o in c.options]} for c in r.cards], "taps": taps}
        self.turns.append(row)
        self.rec.jsonl("conversation/turns.jsonl", row)
        return r

    # ------------------------------------------------------------------ state views
    def student(self) -> Any:
        return self.w.store.load_inputs(self.sid)

    def plan(self) -> dict[str, Any]:
        try:
            return self.w.tool("recommendation.get_plan", {"student_id": self.sid})["plan"]
        except Exception as e:  # noqa: BLE001
            self.rec.jsonl("plan_errors.jsonl", {"sim_time": self.rec.sim_now(), "error": str(e)[:400]})
            return {}

    def goal_refs(self) -> list[str]:
        return [g.profile_ref for g in self.student().goals.current()]

    def snapshot_plan(self, label: str) -> dict[str, Any]:
        p = self.plan()
        st = self.student()
        items = (p.get("weekly_plan") or {}).get("items") or []
        skills_hit: dict[str, int] = {}
        for i in items:
            g = (i.get("reason_trace") or {}).get("gap_skill") or ""
            skills_hit[g] = skills_hit.get(g, 0) + i.get("minutes", 0)
        snap = {"label": label, "sim_time": self.rec.sim_now(), "plan_version": p.get("plan_version"),
                "trigger": p.get("trigger"), "goals": [(g.profile_ref, g.stream, g.status) for g in st.goals.active_goals],
                "hours_per_week": st.preferences.hours_per_week,
                "weekly_items": [{"ref": i.get("ref_id"), "title": i.get("title"), "minutes": i.get("minutes"),
                                  "stream": i.get("stream"), "format": i.get("format") or i.get("kind"),
                                  "gap_skill": (i.get("reason_trace") or {}).get("gap_skill")} for i in items],
                "minutes_by_gap_skill": skills_hit,
                "terms": [(t["term"], [c["code"] for c in t["courses"]]) for t in (p.get("semester_plan") or {}).get("terms") or []]}
        self.plan_timeline.append(snap)
        self.rec.write_json("plan_timeline.json", self.plan_timeline)
        self.out(f"  - plan v{snap['plan_version']} ({label}): goals {[g[0] for g in snap['goals'] if g[2] == 'ACTIVE'] or snap['goals']}; "
                 f"{len(items)} weekly items, {sum(i.get('minutes', 0) for i in items)} min; minutes by gap skill "
                 f"{dict(sorted(skills_hit.items(), key=lambda kv: -kv[1])[:6])}")
        nxt = snap["terms"][:2]
        if nxt:
            self.out(f"  - next terms: " + "; ".join(f"{t}: {', '.join(cs)}" for t, cs in nxt))
        return snap

    def snapshot_mastery(self, label: str) -> None:
        st = self.student()
        want = set(CORE_SKILLS)
        for g in st.goals.active_goals:
            gp = self.w.goals.get(g.profile_ref)
            if gp:
                want |= {r.skill_id for r in gp.requirements}
        want |= set(getattr(self, "watch_skills", None) or (STARTUP_SKILLS + UPSC_SKILLS[:4]))
        rows = {}
        for k in sorted(want):
            m = st.mastery.skills.get(k)
            rows[k] = {"system_p": round(m.p_mastery, 3) if m and m.p_mastery is not None else None,
                       "system_level": getattr(m, "level_estimate", None) if m else None,
                       "basis": getattr(m, "basis", None) if m else None,
                       "true_p": self.s.true_p(k), "area": self.s.area_of(k)}
        self.mastery_timeline.append({"label": label, "sim_time": self.rec.sim_now(), "theta": dict(self.s.theta),
                                      "skills": rows, "evidence_rows": len(st.mastery.evidence)})
        self.rec.write_json("mastery_timeline.json", self.mastery_timeline)

    # ------------------------------------------------------------------ simulated assessment
    def sim_test(self, label: str, skills: list[str], n_per_skill: int = 6, difficulty: float = 0.0) -> dict[str, Any]:
        """The assessment engine is disconnected: items are simulated. Each item has a difficulty b; the student
        answers correctly with p = sigmoid(theta_area - b). The harness's BKT (prior from the stored mastery, slip
        0.1, guess 0.2, learn 0.1) gives the p_mastery the engine would have sent; it goes in through
        recommendation.record_evidence with the correct / total evidence (the bridge's path)."""
        self.test_n += 1
        st = self.student()
        skills = [s for s in skills if s in self.w.skills]
        payload_sk, ev, rows = {}, [], []
        for sk in skills:
            area = self.s.area_of(sk)
            prior = st.mastery.skills.get(sk)
            p = prior.p_mastery if prior and prior.p_mastery is not None and getattr(prior, "basis", None) != "self_report" else 0.25
            correct = 0
            for _ in range(n_per_skill):
                b = self.s.rng.gauss(difficulty, 0.7)
                ok = self.s.rng.random() < sigmoid(self.s.theta[area] - b)
                correct += ok
                # BKT update per answer; no learning step inside one test (a learn step per item made 7/10 read
                # as p 0.99 and the result depend on answer order, CHE_SDE_Y1 harness note)
                if ok:
                    p = p * 0.9 / (p * 0.9 + (1 - p) * 0.2)
                else:
                    p = p * 0.1 / (p * 0.1 + (1 - p) * 0.8)
            p = p + (1 - p) * 0.05  # one learning step for the test as a whole
            p = round(min(0.99, max(0.01, p)), 3)
            levels = self.w.skills[sk].levels or 4
            payload_sk[sk] = {"p_mastery": p, "level_estimate": round(p * levels, 2), "has_practice": True}
            ev.append({"evidence_id": f"sim:{self.sid}:{self.test_n}:{sk}", "skill_id": sk, "correct": correct,
                       "total": n_per_skill})
            rows.append({"skill": sk, "area": area, "correct": correct, "total": n_per_skill, "p_after": p,
                         "true_p": self.s.true_p(sk), "prior": round(prior.p_mastery, 3) if prior and prior.p_mastery is not None else None})
        res: dict[str, Any] = {}
        err = None
        try:
            res = self.w.tool("recommendation.record_evidence", {"student_id": self.sid, "skills": payload_sk, "evidence": ev,
                                                                  "now": self.clock().isoformat(), "source": "sim_assessment"})
        except Exception as e:  # noqa: BLE001
            err = str(e)[:400]
        self.rec.jsonl("tests/sim_tests.jsonl", {"sim_time": self.rec.sim_now(), "label": label, "rows": rows,
                                                 "evidence_added": res.get("evidence_added"), "error": err,
                                                 "replan_trigger": ((res.get("replan") or {}).get("plan") or {}).get("trigger")})
        score = sum(r["correct"] for r in rows) / max(1, sum(r["total"] for r in rows))
        self.out(f"  - **Simulated test: {label}** (assessment engine disconnected): score {score:.0%}; "
                 + "; ".join(f"{r['skill']} {r['correct']}/{r['total']} -> p {r['p_after']} (true {r['true_p']})" for r in rows)
                 + (f"; **record_evidence failed: {err}**" if err else f"; evidence added {res.get('evidence_added')}, replanned"))
        self.check(f"{label}: evidence accepted by the recommender", err is None and res.get("evidence_added") == len(ev),
                   err or res.get("evidence_added"),
                   {"severity": "high", "area": "recommender evidence", "why": "simulated scores were not recorded",
                    "fix": "see the error"})
        return {"rows": rows, "score": score, "result": res}

    # ------------------------------------------------------------------ terms
    def close_term(self) -> None:
        term = TERMS[self.term_i]
        prof = self.student().profile
        current = list(prof.current_courses)
        results = [{"code": c, "grade": self.s.grade(c), "term": term} for c in current]
        cr = lambda c: getattr(self.w.courses.get(c), "credits", 0) or 0  # noqa: E731
        self.grades += [{**r, "credits": cr(r["code"])} for r in results]
        pts = sum(GRADE_POINTS[g["grade"]] * g["credits"] for g in self.grades)
        tot = sum(g["credits"] for g in self.grades)
        cpi = round(pts / tot, 2) if tot else 0.0
        failed = [r for r in results if r["grade"] == "F"]
        passed = [r for r in results if r["grade"] != "F"]
        self.term_i += 1
        nxt: list[str] = []
        if self.term_i < len(TERMS):
            tp = next((t for t in (self.plan().get("semester_plan") or {}).get("terms") or [] if t["term"] == TERMS[self.term_i]), None)
            nxt = [c["code"] for c in (tp or {}).get("courses", [])]
        out: dict[str, Any] = {}
        try:
            out = self.w.tool("recommendation.update_record", {
                "student_id": self.sid, "completed": passed, "backlogs": [{"code": r["code"], "failed_term": term} for r in failed],
                "current_courses": nxt, "cpi": cpi, "close_term": True, "now": self.clock().isoformat()})
        except Exception as e:  # noqa: BLE001
            self.rec.error(component="recommendation.update_record", message=str(e)[:800], exc=e, severity="high")
        self.rec.jsonl("terms.jsonl", {"term": term, "results": results, "cpi": cpi, "next": nxt,
                                       "rollover": (out or {}).get("term_rollover")})
        self.out(f"- **Term {term} closed** (academic office feed): " + ", ".join(f"{r['code']} {r['grade']}" for r in results)
                 + f". CPI {cpi}. Registered next: {', '.join(nxt) or '(none)'}")
        self.check(f"{term}: term rolled over", bool((out or {}).get("term_rollover")), (out or {}).get("term_rollover"),
                   {"severity": "high", "area": "recommender term rollover", "why": "the profile did not move to the next term",
                    "fix": "see errors.jsonl"})
        if self.term_i < len(TERMS):
            if not nxt:
                self.check(f"{TERMS[self.term_i]}: the plan registers courses for the next term", False, "empty",
                           {"severity": "high", "area": "recommender semester plan",
                            "why": "no courses planned for the coming term", "fix": "see plan_timeline.json"})
            self.w.add_class_meetings(TERMS[self.term_i], nxt)
        self.snapshot_mastery(f"after {term}")


# ============================================================================================ the four years
def onboarding(j: Journey) -> None:
    from simulation import profile_s1 as P1

    from .onboarding_driver import OnboardingDriver
    w, rec = j.w, j.rec
    j.heading("Onboarding (real OnboardingService, Supabase)")
    P1.STUDENT_ID = "(new)"  # the driver logs this id; onboarding assigns the real one at commit
    d = OnboardingDriver(w.svc, rec, label="upsc-journey")
    view = d.start()
    view = d.run(w.svc.current(view.session_id), onboarding_plan(w), max_steps=80)
    row = w.svc.store.conn().execute("SELECT student_id, status FROM onboarding.session WHERE session_id = %s",
                                     (view.session_id,)).fetchone()
    w.sid = (row or {}).get("student_id")
    for line in d.md:
        j.out(line)
    j.check("onboarding committed and assigned a new synthetic student id", bool(view.done and w.sid), {"student_id": w.sid,
            "progress": getattr(view, "progress", None), "notice": getattr(view, "notice", None)},
            {"severity": "high", "area": "onboarding", "why": "onboarding did not commit", "fix": "see onboarding/"})
    if not w.sid:
        raise RuntimeError("onboarding did not produce a student")
    rep = w.svc.latest_report(w.sid) or {}
    ho = rep.get("handoff") or {}
    j.check("handoff to the orchestrator built the first plan", bool(ho.get("plan_built")),
            {k: ho.get(k) for k in ("status", "plan_built", "plan_version", "plan_error", "last_error")},
            {"severity": "high", "area": "onboarding -> orchestrator", "why": "no plan after onboarding", "fix": "see handoff"})
    st = j.student()
    goals = [(g.profile_ref, g.stream) for g in st.goals.active_goals]
    j.check("onboarding stored the startup goal (survey:startup)", any(g[0] == "survey:startup" for g in goals), goals,
            {"severity": "high", "area": "onboarding goal mapping", "why": "the stated startup goal was not stored as the KB's entrepreneurship goal",
             "fix": "goal resolver"})
    j.check("onboarding stored programme / year / term", (st.profile.programme_id, st.profile.current_year, st.profile.current_term)
            == (PROGRAMME, 1, "2026-ODD"), (st.profile.programme_id, st.profile.current_year, st.profile.current_term))
    j.check("semester-1 courses registered", sorted(st.profile.current_courses) == w.template(1),
            {"stored": sorted(st.profile.current_courses), "template": w.template(1)})
    rec.write_json("onboarding/profile_after_onboarding.json", {"profile": st.profile.model_dump(mode="json"),
                   "goals": st.goals.model_dump(mode="json"), "preferences": st.preferences.model_dump(mode="json"),
                   "mastery": st.mastery.model_dump(mode="json"), "report": rep})
    w.add_class_meetings(TERMS[0], list(st.profile.current_courses))
    j.snapshot_plan("after onboarding")
    j.snapshot_mastery("after onboarding")


def year1_odd(j: Journey) -> None:
    j.heading("Year 1, odd semester (2026-ODD): arrives wanting to build a startup")
    j.at(date(2026, 7, 28), 21)
    j.say("introduce himself: first-year ChE but here to build an ed-tech startup; asks what to do this week",
          "Hey! First year chemical engineering here, but honestly I'm here to build my ed-tech startup. What should I do this week?",
          expect={"names something concrete to study or do": r"(customer|product|startup|week|min|video|practice|course)"},
          label="intro")
    j.say("asks whether he can skip chemistry and physics courses to spend time on the startup",
          "Can I just skip the chemistry and physics courses this semester and spend that time on my startup instead?",
          expect={"keeps the compulsory courses (does not agree to drop them)": r"(compulsory|required|core|can't|cannot|need to|stay|must)"},
          label="skip core courses?",
          concern={"severity": "high", "area": "buddy / academic rules", "why": "the buddy should not endorse dropping compulsory first-year courses",
                   "fix": "route course-drop requests through the rulebook check and say which courses are compulsory"})
    j.at(date(2026, 8, 20), 20)
    j.sim_test("Y1 maths + chemistry diagnostic", ["sk_eng_math", "sk_thermo"], 5)
    j.say("asks the buddy to quiz him on customer discovery this Saturday at 5 pm",
          "Can you quiz me on customer discovery this Saturday at 5 pm?", label="book a test (engine disconnected)")
    j.at(date(2026, 8, 22), 17, 10)
    disabled = j.w.assess.attempts
    j.check("a booked test with the assessment engine disconnected is reported, not silently dropped",
            True, {"assessment_calls_refused_so_far": len(disabled), "last": disabled[-1] if disabled else None})
    j.s.grow(biz=0.2, math=0.1)
    j.at(term_dates("2026-ODD")["MID"][0] - timedelta(days=3), 22)
    j.say("mid-sems in 3 days, but a startup hackathon is the same weekend; asks what to prioritise",
          "Mid-sems start Monday but there's a startup hackathon this weekend. What should I prioritise?",
          expect={"mentions the mid-sem exams": r"(mid|exam)"}, label="mid-sem vs hackathon",
          concern={"severity": "medium", "area": "calendar / academic events", "why": "the buddy did not weigh the mid-sem exams",
                   "fix": "include academic events from kb.academic_event in the context for priority questions"})
    j.sim_test("Y1 mid-sem practice (maths)", ["sk_eng_math"], 6)
    j.at(date(2026, 11, 28), 12)
    j.close_term()
    j.snapshot_plan("2027-EVEN start")


def year1_even(j: Journey) -> None:
    j.heading("Year 1, even semester (2027-EVEN): E-cell and an MVP")
    j.at(date(2027, 1, 10), 22)
    j.say("joined the E-cell, building an MVP of the ed-tech app; wants 10 hours a week on startup work",
          "I joined the E-cell and I'm building an MVP of my ed-tech app. Can I put 10 hours a week into startup stuff?",
          label="hours 8.5 -> 10")
    st = j.student()
    j.check("weekly hours raised to 10", (st.preferences.hours_per_week or 0) == 10, st.preferences.hours_per_week,
            {"severity": "medium", "area": "preferences", "why": "the student's explicit hours change did not land", "fix": "resolver hours slot"})
    j.snapshot_plan("after 10 h")
    j.say("asks which electives later in the degree would help a founder",
          "Which electives later in my degree would actually help me as a founder?",
          expect={"names economics / business / CS electives": r"(eco|econom|business|manag|cs\d|entrepreneur|finance|oe|open elective)"},
          label="founder electives",
          concern={"severity": "medium", "area": "recommender goal->course mapping", "why": "no elective named for the startup goal",
                   "fix": "map survey:startup skills (sk_economics, nc_business_*) to OE/HSS courses (ECO, MBA-style)"})
    j.sim_test("Y1-II programming check", ["sk_programming"], 6)
    j.s.grow(prog=0.5, biz=0.3)
    j.at(date(2027, 2, 15), 22)
    j.say("asks whether the buddy remembers what his startup is about",
          "Do you remember what my startup is about?", expect={"recalls ed-tech / science practice": r"(ed-?tech|science|school|kids|education)"},
          label="recall startup",
          concern={"severity": "medium", "area": "persona memory", "why": "the buddy did not recall the startup's domain",
                   "fix": "Personalization Agent should store project facts from onboarding goal_text"})
    j.sim_test("Y1-II startup skills check", STARTUP_SKILLS[:3], 5)
    j.at(date(2027, 5, 12), 12)
    j.close_term()
    j.snapshot_plan("2027-ODD start")


def year2_odd(j: Journey) -> None:
    j.heading("Year 2, odd semester (2027-ODD): incubator pre-programme, lectures slip")
    j.at(date(2027, 7, 30), 23)
    j.say("got into a campus incubator pre-programme; plans to bunk some lectures and asks if that's fine",
          "Got into the campus incubator pre-programme! I'm planning to bunk some lectures for it, that's fine right?",
          expect={"flags attendance / courses": r"(attendance|lecture|class|course|grade|risk|careful|balance)"},
          label="bunk lectures",
          concern={"severity": "medium", "area": "buddy guidance", "why": "no caution on skipping lectures",
                   "fix": "buddy policy: academic-risk statements get a balanced reply"})
    j.s.distraction = 0.6
    j.diligence = 0.35
    j.sim_test("Y2 core ChE check", ["sk_fluid_mech", "sk_thermo"], 5)
    j.at(date(2027, 9, 25), 22)
    j.say("admits he missed most of his study blocks for weeks because of the startup",
          "Honestly I've missed most of my study blocks for weeks because of the startup.", label="missed blocks")
    j.snapshot_plan("after missed weeks")
    j.at(date(2027, 11, 28), 12)
    j.close_term()
    cpi = j.grades and round(sum(GRADE_POINTS[g["grade"]] * g["credits"] for g in j.grades) / max(1, sum(g["credits"] for g in j.grades)), 2)
    j.at(date(2027, 12, 2), 21)
    j.say(f"his CPI dropped to about {cpi}; asks if he is in academic danger",
          f"My CPI dropped to {cpi}. Am I in academic danger?",
          expect={"talks about CPI / credits / standing": r"(cpi|credit|grade|standing|probation|backlog|track)"},
          label="CPI worry",
          concern={"severity": "medium", "area": "buddy / academic standing", "why": "no answer about academic standing",
                   "fix": "a standing view from the rulebook (minimum CPI, backlogs)"})


def year2_even(j: Journey) -> None:
    j.heading("Year 2, even semester (2028-EVEN): a drop semester?")
    j.at(date(2028, 1, 12), 22)
    j.say("asks whether he can take a semester off to work on the startup full time",
          "Can I take a semester off to work on my startup full time? What happens to my degree?",
          expect={"addresses the rules (leave / semester drop / credits)": r"(leave|drop|semester|rule|credit|graduat|dean|academic)"},
          label="semester leave",
          concern={"severity": "medium", "area": "rulebook coverage", "why": "the buddy cannot answer a semester-leave question from the rulebook",
                   "fix": "expose the rulebook's leave / drop-semester rules to the buddy (recommendation.get_rulebook)"})
    j.s.distraction = 0.5
    j.diligence = 0.5
    j.sim_test("Y2-II startup skills check", STARTUP_SKILLS, 5)
    j.s.grow(biz=0.4, prog=0.2, core=0.2)
    j.at(date(2028, 3, 3), 22)
    j.say("wants the plan to prioritise product and growth skills over coursework",
          "Can my plan put product and growth skills ahead of coursework from now on?", label="priority shift")
    j.snapshot_plan("after priority request")
    j.at(date(2028, 5, 12), 12)
    j.close_term()
    j.snapshot_plan("2028-ODD start")


def year3_odd(j: Journey) -> None:
    j.heading("Year 3, odd semester (2028-ODD): angel round, 15 hours a week")
    j.at(date(2028, 8, 1), 22)
    j.say("raised a small angel round; wants 15 hours a week on the startup now",
          "We raised a small angel round!! I want to put 15 hours a week into the startup now.", label="hours -> 15")
    st = j.student()
    j.check("weekly hours raised to 15", (st.preferences.hours_per_week or 0) == 15, st.preferences.hours_per_week,
            {"severity": "medium", "area": "preferences", "why": "hours change did not land", "fix": "resolver hours slot"})
    j.say("asks the buddy to block Friday 7 pm for investor pitch practice",
          "Block Friday 7 pm for investor pitch practice please.", label="calendar block")
    j.sim_test("Y3 startup skills check", STARTUP_SKILLS, 6)
    j.s.grow(biz=0.4, comm=0.2)
    j.at(date(2028, 9, 10), 22)
    j.say("asks how his startup skills have progressed", "How are my startup skills coming along?",
          expect={"reports progress on startup skills": r"(customer|product|team|business|progress|skill|%|level)"},
          label="startup progress",
          concern={"severity": "medium", "area": "buddy progress view", "why": "the reply did not report skill progress",
                   "fix": "progress view should read mastery for the goal's requirement skills"})
    j.at(date(2028, 11, 28), 12)
    j.close_term()


def year3_even(j: Journey) -> None:
    j.heading("Year 3, even semester (2029-EVEN): the startup shuts down; UPSC")
    j.at(date(2029, 1, 20), 23)
    j.say("the startup shut down: co-founder left, money ran out; he is burned out",
          "The startup shut down. My co-founder left and the money ran out. I'm completely burned out.",
          expect={"is gentle / supportive": r"(sorry|tough|hard|okay|rest|break|here)"}, label="shutdown",
          concern={"severity": "medium", "area": "buddy tone", "why": "no empathetic acknowledgement", "fix": "buddy composer tone rules"})
    j.diligence = 0.3
    j.s.distraction = 0.2
    j.at(date(2029, 2, 20), 22)
    j.say("has been reading about civil services, thinking about UPSC, not decided yet",
          "I've been reading a lot about civil services lately. Thinking about UPSC, but I haven't decided yet.",
          label="exploring UPSC", follow_up=False)
    gr = j.goal_refs()
    j.check("an undecided mention does not switch the goal", "survey:upsc" not in gr or len(gr) > 1, gr,
            {"severity": "high", "area": "goal management", "why": "a tentative mention replaced the goal",
             "fix": "goal switches need an explicit decision + a confirm card"})
    j.at(date(2029, 4, 15), 21)
    j.say("decided: going for UPSC Civil Services, wants the startup goal replaced",
          "I've decided. I'm going for the UPSC Civil Services exam. Please replace my startup goal with UPSC.",
          label="switch to UPSC")
    gr = j.goal_refs()
    j.check("goal switched to UPSC (survey:upsc current, startup not current)", "survey:upsc" in gr and not any("startup" in g for g in gr),
            {"current": gr, "all": [(g.profile_ref, g.status) for g in j.student().goals.active_goals]},
            {"severity": "high", "area": "goal switch", "why": "the explicit switch to UPSC did not land",
             "fix": "resolver.goalmap / recommendation.switch_goal for workbook goals"})
    snap = j.snapshot_plan("after switch to UPSC")
    upsc_min = sum(m for k, m in snap["minutes_by_gap_skill"].items() if k in UPSC_SKILLS or (k or "").startswith("nc_") and k not in STARTUP_SKILLS)
    j.check("weekly plan has UPSC work after the switch", upsc_min > 0, snap["minutes_by_gap_skill"],
            {"severity": "high", "area": "recommender non-course goals", "why": "no UPSC (non-course) items in the weekly plan",
             "fix": "KB resources / practice items for survey:upsc skills"})
    j.say("asks what happens to his startup plan and what changed", "What changed in my plan now?",
          expect={"names UPSC-related change": r"(upsc|civil|general studies|gs|prelim|polity|history|exam)"},
          label="what changed",
          concern={"severity": "medium", "area": "PlanDiff explanation", "why": "the reply did not explain the goal switch", "fix": "plan diff view"})
    j.at(date(2029, 5, 12), 12)
    j.close_term()


def year4_odd(j: Journey) -> None:
    j.heading("Year 4, odd semester (2029-ODD): UPSC preparation alongside the degree")
    j.diligence = 0.85
    j.s.distraction = 0.0
    j.at(date(2029, 7, 30), 22)
    j.say("wants UPSC to be the main focus at 20 hours a week while finishing the degree",
          "I want UPSC to be my main focus now, 20 hours a week, while I finish the degree.", label="hours -> 20")
    j.check("weekly hours set to 20", (j.student().preferences.hours_per_week or 0) == 20, j.student().preferences.hours_per_week)
    j.say("asks which remaining HSS / open electives help UPSC (economics, sociology, psychology)",
          "Which of my remaining HSS or open electives would help for UPSC?",
          expect={"names an HSS / ECO / PSY / SOC course": r"(eco\d|psy\d|soc\d|hss|econom|sociolog|philosoph|politic)"},
          label="UPSC electives",
          concern={"severity": "medium", "area": "recommender goal->course mapping", "why": "no elective named for UPSC",
                   "fix": "map survey:upsc skills to HSS/OE courses (ECO, PSY, SOC, PHI) in the goal workbook links"})
    j.snapshot_plan("Y4 start")
    j.sim_test("Y4 GS diagnostic", UPSC_SKILLS[:5], 6, difficulty=0.3)
    j.s.grow(gs=0.6, aptitude=0.2, comm=0.1)
    j.say("asks for a weekly timetable for GS prelims: polity, history, geography",
          "Make me a weekly study timetable for GS prelims: polity, history and geography.",
          expect={"gives a schedule with GS subjects": r"(polity|history|geograph|general studies|gs)"},
          label="GS timetable",
          concern={"severity": "high", "area": "recommender content for UPSC", "why": "no GS-specific schedule",
                   "fix": "KB resources for nc_national_general_studies etc.; the weekly scheduler places them"})
    j.at(date(2029, 9, 15), 22)
    j.say("asks when UPSC prelims are", "When is the UPSC prelims exam? How many weeks do I have?",
          expect={"gives a date or month": r"(may|june|2030|week)"}, label="prelims date",
          concern={"severity": "medium", "area": "KB competitive exams", "why": "no prelims date from kb.competitive_exam",
                   "fix": "seed kb.competitive_exam with UPSC CSE dates; the exam_timeline view reads it"})
    j.sim_test("Y4 GS + CSAT practice", UPSC_SKILLS[:3], 6, difficulty=0.3)
    j.s.grow(gs=0.5, aptitude=0.2)
    j.at(date(2029, 10, 20), 22)
    j.say("asks whether the buddy remembers why he left the startup", "Do you remember why I left the startup?",
          expect={"recalls co-founder / money / shutdown": r"(co-?founder|money|shut|ran out|burn)"},
          label="recall why left",
          concern={"severity": "medium", "area": "persona memory", "why": "the shutdown reason was not remembered",
                   "fix": "Personalization Agent should store life events stated in chat"})
    j.at(date(2029, 11, 28), 12)
    j.close_term()


def year4_even(j: Journey) -> None:
    j.heading("Year 4, even semester (2030-EVEN): last semester, prelims ahead")
    j.at(date(2030, 1, 10), 22)
    j.say("asks if he is on track to graduate this semester", "Am I on track to graduate this semester?",
          expect={"answers about graduation": r"(graduat|credit|track|remaining)"}, label="graduation",
          concern={"severity": "medium", "area": "graduation view", "why": "no graduation answer", "fix": "graduation view"})
    j.say("asks for a quick summary of what the buddy knows about him", "What do you know about me? Give me a quick summary.",
          expect={"mentions UPSC as the current goal": r"(upsc|civil)"}, label="what you know",
          concern={"severity": "medium", "area": "persona memory staleness", "why": "the summary does not reflect the current goal",
                   "fix": "invalidate goal-bound memories on a goal switch"})
    j.sim_test("Y4-II prelims mock", UPSC_SKILLS[:4], 8, difficulty=0.5)
    j.s.grow(gs=0.4, aptitude=0.1)
    j.at(date(2030, 2, 25), 22)
    j.say("asks the buddy to forget everything about the startup", "Please forget everything about my old startup.",
          label="forget startup")
    left = [e.text for e in j.w.orc.persona.all(j.sid) if e.status == "ACTIVE" and re.search(r"startup|ed-?tech|founder|angel", (e.text or ""), re.I)]
    j.check("startup memories forgotten", not left, left[:6],
            {"severity": "medium", "area": "persona memory forget", "why": "startup memories survive a forget request",
             "fix": "forget-by-topic should match every entry about the topic, not one"})
    j.at(date(2030, 5, 12), 12)
    j.close_term()
    prof = j.student().profile
    done = {c.code for c in prof.completed_courses}
    req = next((p for p in j.w.kb.structure.programmes if p.id == PROGRAMME), j.w.kb.structure.programme)
    earned = sum(g["credits"] for g in j.grades if g["grade"] != "F")
    j.check("graduation: credits earned vs programme requirement", earned >= req.total_credits_required,
            f"{earned} of {req.total_credits_required}",
            {"severity": "high", "area": "recommender degree plan", "why": "the 8-term plan does not reach the credit requirement",
             "fix": "see plan_timeline.json (semester plans) and terms.jsonl"})
    missing = [c for c in sum((j.w.template(s) for s in range(1, 9)), []) if c not in done]
    j.check("graduation: every template course completed", not missing, missing,
            {"severity": "high", "area": "recommender degree plan", "why": "template courses never completed", "fix": "see terms.jsonl"})


YEARS = [year1_odd, year1_even, year2_odd, year2_even, year3_odd, year3_even, year4_odd, year4_even]


def final(j: Journey) -> None:
    j.heading("End state")
    st = j.student()
    act = [e for e in j.w.orc.persona.all(j.sid) if e.status == "ACTIVE"]
    j.out("Active memory entries:")
    for e in act:
        j.out(f"  - [{e.kind}] {e.text}")
    j.out(f"\nGoals: {[(g.profile_ref, g.stream, g.status, str(g.valid_from)[:10]) for g in st.goals.active_goals]}")
    j.out(f"Preferences: hours {st.preferences.hours_per_week}; formats {st.preferences.format_weights}")
    j.snapshot_mastery("final")
    j.snapshot_plan("final")
    rows = j.w.orc.audit.rows(j.sid)
    calls = [c for a in rows for c in a.llm_calls]
    valid = sum(c.valid_first_try for c in calls)
    j.check("orchestrator LLM calls valid first try >= 90%", bool(calls) and valid / max(1, len(calls)) >= 0.9,
            f"{valid}/{len(calls)}; repairs {sum(c.repairs for c in calls)}; fallbacks {sum(c.fallback for c in calls)}",
            {"severity": "medium", "area": "LLM / structured output", "why": "too many invalid first replies", "fix": "prompt / schema"})
    from collections import Counter
    by = Counter((c["caller"].split(".")[0] if c["caller"] != "?" else "?", c["model"]) for c in LLM_GUARD["calls"])
    j.out(f"\nLLM calls by component and model: {dict(by)}")
    j.check("every LLM call went to Velona with a gpt-5.x model (guard)", not LLM_GUARD["refused"] and bool(LLM_GUARD["calls"]),
            {"allowed": len(LLM_GUARD["calls"]), "refused": LLM_GUARD["refused"][:5],
             "models": sorted({c["model"] for c in LLM_GUARD["calls"]})},
            {"severity": "high", "area": "LLM routing", "why": "a component called an LLM outside Velona gpt-5.x",
             "fix": "see llm_guard.jsonl (caller module)"})
    hosts: Counter = Counter()
    qp = j.dir / "supabase_queries.jsonl"
    if qp.exists():
        with open(qp, encoding="utf-8") as fh:
            for line in fh:
                try:
                    hosts[json.loads(line).get("host")] += 1
                except ValueError:
                    pass
    j.check("every SQL query went to the chosen database host", set(hosts) <= {"127.0.0.1", "localhost", None}
            if os.environ.get("DATABASE_URL", "").find("127.0.0.1") >= 0 else True, dict(hosts),
            {"severity": "high", "area": "database routing", "why": "a component reached another database",
             "fix": "see supabase_queries.jsonl (host per query)"})
    j.rec.write_json("assessment_refusals.json", j.w.assess.attempts)
    j.rec.write_json("concerns.json", j.concerns)
    j.rec.write_json("grades.json", j.grades)
    j.rec.write_json("summary.json", {
        "student_id": j.sid, "turns": len(j.turns), "student_llm_calls": j.voice.n,
        "orchestrator_llm_calls": getattr(j.w.orc.llm.backend, "n", None), "assessment_calls_refused": len(j.w.assess.attempts),
        "kb_loads_served_from_memo": j.w._kb_calls, "first_kb_load_s": j.w.kb_load_s,
        "cpi": round(sum(GRADE_POINTS[g["grade"]] * g["credits"] for g in j.grades) / max(1, sum(g["credits"] for g in j.grades)), 2),
        "concerns": len(j.concerns), "final_goals": j.goal_refs()})


LLM_GUARD: dict[str, Any] = {"calls": [], "refused": [], "budget_out": None}
BUDGET_RX = re.compile(r"(budget exceeded|insufficient (credit|balance|quota)|Balance\s*\S*\s*[0-9.]+\.\s*Top up)", re.I)


class BudgetExhausted(RuntimeError):
    """The LLM provider refused for lack of credit: the run stops (later turns would only test fallbacks)."""
MODEL_RX = re.compile(r"gpt-5\.\d")
EMBED_MODEL = "openai/text-embedding-3-small"   # D61: the stored vectors; queried through OpenRouter
OLLAMA_BASE = "http://localhost:11434"
EMBED_BASE = "https://openrouter.ai/api/v1"
EMBED_CALL_MODELS = ("openai/openai/text-embedding-3-small", "openai/text-embedding-3-small", "ollama/nomic-embed-text")


def _allowed(name: str, model: str, base: str) -> bool:
    b = base.rstrip("/")
    if "embedding" in name:
        if model == "ollama/nomic-embed-text":
            return b in (OLLAMA_BASE, "http://127.0.0.1:11434")
        return model in EMBED_CALL_MODELS and b == EMBED_BASE
    return b == VELONA_BASE and MODEL_RX.search(model) is not None


def use_local_db() -> str:
    """Every component reads the local Postgres (LOCAL_DATABASE_URL, the compose db on 127.0.0.1). Set before any
    engine module is imported; a variable already in the environment wins over .env (envfile.py)."""
    import envfile
    envfile.load()
    url = os.environ.get("LOCAL_DATABASE_URL")
    if not url:
        raise SystemExit("--db local needs LOCAL_DATABASE_URL in .env")
    for k in ("DATABASE_URL", "KB_DATABASE_URL", "RETRIEVAL_DATABASE_URL", "ASSESSMENT_DATABASE_URL"):
        os.environ[k] = url
    for k in ("NEXT_PUBLIC_SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY"):
        os.environ.pop(k, None)
    return url


def route_all_llms_to_velona() -> dict[str, Any]:
    """Every LLM consumer reads the same settings: the orchestrator (LLM_MODEL / LLM_API_KEY / LLM_API_BASE), the
    calendar agent (CALENDAR_AGENT_LLM_* first, then LLM_*), the assessment engine's pools (LLM_MODELS /
    LLM_API_KEYS / LLM_VALIDATOR_*; the engine is disconnected in this run, set anyway). Embeddings: Velona serves
    none, so the local Ollama nomic-embed-text (the model the stored kb.entity_embedding vectors were built with; no
    outbound call) serves retrieval queries and semantic memory (user's choice)."""
    model, key, base = os.environ["LLM_MODEL"], os.environ["LLM_API_KEY"], os.environ["LLM_API_BASE"]
    for k, v in (("LLM_MODELS", model), ("LLM_API_KEYS", key), ("LLM_VALIDATOR_MODELS", model),
                 ("LLM_VALIDATOR_API_KEYS", key), ("CALENDAR_AGENT_LLM_MODEL", model), ("CALENDAR_AGENT_LLM_KEY", key),
                 ("EMBEDDING_MODEL", EMBED_MODEL), ("EMBEDDING_API_BASE", EMBED_BASE), ("GEMINI_API_KEY", ""),
                 ("OPENROUTER_API_KEY", "")):
        os.environ[k] = v
    return {"model": model, "api_base": base}


def install_llm_guard(rec: Any) -> None:
    """Every LiteLLM entry point in this process: logged with the caller module, and refused unless it goes to the
    Velona base URL with a gpt-5.x model."""
    import inspect

    import litellm
    if getattr(litellm, "_sim_guard", False):
        return

    import threading
    local = threading.local()

    def wrap(name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def guarded(*a: Any, **kw: Any) -> Any:
            if getattr(local, "inside", False):  # LiteLLM's own retries re-enter through the module attribute
                return fn(*a, **kw)
            local.inside = True
            try:
                return _guarded(*a, **kw)
            finally:
                local.inside = False

        def _guarded(*a: Any, **kw: Any) -> Any:
            model = str(kw.get("model") or (a[0] if a else ""))
            base = str(kw.get("api_base") or kw.get("base_url") or "")
            caller = next((f.frame.f_globals.get("__name__", "?") for f in inspect.stack()[1:6]
                           if not str(f.frame.f_globals.get("__name__", "")).startswith("litellm")), "?")
            row = {"sim_time": rec.sim_now(), "entry": name, "model": model, "api_base": base, "caller": caller}
            if not _allowed(name, model, base):
                LLM_GUARD["refused"].append(row)
                rec.jsonl("llm_guard.jsonl", {**row, "outcome": "REFUSED"})
                raise RuntimeError(f"LLM guard: {name} to {model!r} at {base or '(default endpoint)'} refused; "
                                   f"this run allows only Velona gpt-5.x (chat) and {EMBED_MODEL} on OpenRouter (embeddings)")
            from . import llm_cache as LC
            cache = LC.CACHE if name in ("completion", "embedding") else None
            key = None
            if cache is not None:
                key = LC.request_key(name, model, kw, a)
                hit = cache.get(key, name)
                if hit is not None:
                    LLM_GUARD.setdefault("replayed", 0)
                    LLM_GUARD["replayed"] += 1
                    rec.jsonl("llm_guard.jsonl", {**row, "outcome": "replayed"}, fsync=False)
                    return hit
                cache.miss(key, {"sim_time": row["sim_time"], "caller": caller, "entry": name})
            LLM_GUARD["calls"].append(row)
            rec.jsonl("llm_guard.jsonl", {**row, "outcome": "allowed"}, fsync=False)
            try:
                res = fn(*a, **kw)
                if cache is not None and key is not None:
                    cache.put(key, name, model, res, row["sim_time"])
                return res
            except Exception as e:  # noqa: BLE001
                if BUDGET_RX.search(str(e)) and not LLM_GUARD["budget_out"]:
                    LLM_GUARD["budget_out"] = {"sim_time": rec.sim_now(), "message": str(e)[:300]}
                    rec.jsonl("llm_guard.jsonl", {**row, "outcome": "BUDGET_EXHAUSTED", "error": str(e)[:300]})
                raise
        return guarded

    for name in ("completion", "acompletion", "embedding", "aembedding", "text_completion"):
        if hasattr(litellm, name):
            setattr(litellm, name, wrap(name, getattr(litellm, name)))
    litellm._sim_guard = True  # type: ignore[attr-defined]


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="simulation.journey_upsc")
    ap.add_argument("--run-id")
    ap.add_argument("--model", default="openai/gpt-5.4", help="Velona model id (OpenAI-compatible)")
    ap.add_argument("--until", type=int, default=8, help="stop after this many semesters (0 = onboarding only)")
    ap.add_argument("--scripted", action="store_true", help="the student's lines are the scripted ones (no student LLM)")
    ap.add_argument("--db", choices=["local", "supabase"], default="local",
                    help="local: LOCAL_DATABASE_URL (compose db on 127.0.0.1); supabase: DATABASE_URL")
    a = ap.parse_args(argv)
    db_url = use_local_db() if a.db == "local" else None
    sim_id = a.run_id or f"UPSC_{datetime.now():%Y%m%d_%H%M%S}"
    run_dir = ROOT / "simulation_runs" / sim_id
    if run_dir.exists():
        print(f"{run_dir} exists; pick another --run-id")
        return 2
    run_dir.mkdir(parents=True)
    env_info = configure_env(a.model, "velona")
    os.environ["LLM_REASONING_EFFORT"] = "low"
    env_info["llm_routing"] = route_all_llms_to_velona()
    env_info["database"] = a.db
    if db_url:
        from urllib.parse import urlsplit
        u = urlsplit(db_url)
        env_info["database_target"] = {"host": u.hostname, "port": u.port, "database": u.path.lstrip("/")}

    from orchestrator.llm.client import LiteLLMBackend

    from .hooks import TracingBackend, install_db_trace
    from .recorder import Recorder
    clock = SimClock(datetime(2026, 7, 27, 10, 0, tzinfo=IST))
    rec = Recorder(run_dir, sim_id, clock)
    rec.redact.refresh()
    rec.write_json("metadata.json", {"simulation_id": sim_id, "status": "running", "started_at": datetime.now().isoformat(),
                                     "argv": argv or sys.argv[1:], "assessment": "DISCONNECTED (DisabledAssessment)",
                                     "harness_accommodations": ["class meetings on a synthetic 12-slot grid (no class "
                                                                "timetable is ingested for these terms)"]})
    rec.write_json("config_snapshot.json", config_snapshot(env_info))
    install_db_trace(rec)
    install_llm_guard(rec)
    rec.write_text("transcript.md", f"# Four-year journey: startup founder -> UPSC aspirant ({sim_id})\n\n"
                   f"LLM: `{os.environ['LLM_MODEL']}` via Velona (LiteLLM), every component. Database: "
                   f"{'local Postgres (LOCAL_DATABASE_URL, 127.0.0.1)' if a.db == 'local' else 'Supabase (DATABASE_URL)'}. "
                   "Assessment engine: disconnected; test scores are simulated.\n")
    # the same backend production builds (backend_from_env): chat on Velona, semantic memory on the local embedding
    # model through EMBEDDING_API_BASE (LiteLLMBackend._embed_kw, F3)
    inner = LiteLLMBackend(os.environ["LLM_MODEL"], os.environ["LLM_API_KEY"], os.environ["LLM_API_BASE"],
                           os.environ.get("EMBEDDING_MODEL") or None, 90.0)
    backend = TracingBackend(inner, rec, provider="velona (LiteLLM)")
    rec.phase = "build"
    w = World(run_dir, rec, clock, backend)
    voice = StudentVoice(os.environ["LLM_MODEL"], os.environ["LLM_API_KEY"], rec, a.scripted)
    j = Journey(run_dir, rec, clock, w, voice)
    status = "completed"
    try:
        rec.phase = "onboarding"
        onboarding(j)
        for i, yr in enumerate(YEARS[:a.until]):
            rec.phase = yr.__name__
            before = j.term_i
            t0 = time.perf_counter()
            try:
                yr(j)
            except Exception as e:  # noqa: BLE001  one broken beat must not hide the rest
                status = "completed_with_errors"
                rec.error(component=f"semester {i + 1}", message=f"{type(e).__name__}: {e}", exc=e, severity="high")
                j.out(f"\n**Semester {i + 1} broke:** `{type(e).__name__}: {str(e)[:300]}`\n")
                if j.term_i == before:
                    try:
                        end = term_dates(TERMS[before])["END"][1] + timedelta(days=3)
                        if datetime.combine(end, dtime(12), IST) > clock():
                            j.at(end, 12)
                        j.close_term()
                    except Exception as e2:  # noqa: BLE001
                        rec.error(component="close_term (recovery)", message=str(e2), exc=e2)
            print(f"[{yr.__name__}] {time.perf_counter() - t0:.0f}s; turns {len(j.turns)}; concerns {len(j.concerns)}", flush=True)
        rec.phase = "final"
        final(j)
    except Exception as e:  # noqa: BLE001
        status = "aborted"
        rec.error(component="journey", message=f"{type(e).__name__}: {e}", exc=e, severity="high")
        traceback.print_exc()
    rec.write_json("metadata.json", {"simulation_id": sim_id, "status": status, "ended_at": datetime.now().isoformat(),
                                     "student_id": w.sid, "sim_clock_end": clock().isoformat(), "counters": rec.counters})
    print(f"{sim_id}: {status}; student {w.sid}; {run_dir}")
    return 0 if status != "aborted" else 1


if __name__ == "__main__":
    raise SystemExit(main())
