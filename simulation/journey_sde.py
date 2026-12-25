"""python -m simulation.journey_sde [--run-id ID] [--model openai/gpt-5.4] [--until 2] [--scripted] [--db local]

Two semesters of one synthetic first-year B.Tech ChE student whose goal is a software-engineer (SDE) role, built
around his mid-semester and end-semester exams. Same stack and rules as simulation/journey_upsc.py:

  onboarding     the real OnboardingService, committed and handed to the orchestrator
  recommender    RecommendationService on PgStore (local Postgres by default)
  orchestrator   the real kernel / Personalization Agent / buddy composer, memory in Postgres
  calendar       the Calendar Object (JSON under the run directory)
  assessment     DISCONNECTED (DisabledAssessment). Test and exam scores are simulated from hidden abilities and
                 recorded through recommendation.record_evidence (the bridge's path); term grades through
                 recommendation.update_record (the academic office feed)
  LLM            Velona gpt-5.x through LiteLLM for every chat call (orchestrator and the student's own lines);
                 embeddings openai/text-embedding-3-small on OpenRouter (EMBEDDING_API_KEY; the model the stored
                 kb vectors were built with); the LiteLLM guard refuses anything else
  resume         every LLM / embedding answer is appended to <run>/llm_cache.jsonl; --resume ID re-runs the journey
                 from the start, answering recorded calls from the file (no credit spent) and going live from the
                 first unrecorded call (simulation/llm_cache.py). Earlier outputs move to <run>/attempts/<n>/

Exam weeks: the Calendar Object reads institute exam weeks from kb.academic_event. A term the KB does not hold
(2026-27-I is not ingested, REVIEW U4) gets its mid-sem / end-sem weeks added here as ACADEMIC_SYNTHETIC events
(dates projected from the ingested pattern, goal_hours_factor 0.5 as the ingested exam weeks carry), recorded in
the run metadata.

Outputs in simulation_runs/<ID>/: transcript.md, checks.jsonl, errors/, conversation/turns.jsonl,
tests/sim_tests.jsonl, mastery_timeline.json, plan_timeline.json, exam_weeks.json, summary.json, llm_guard.jsonl.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import traceback
from datetime import date, datetime, time as dtime, timedelta
from typing import Any, Callable, Optional

from . import journey_upsc as U
from .run import IST, ROOT, SimClock, config_snapshot, configure_env

TERMS = U.TERMS[:2]
SDE_SKILLS = ["sk_dsa", "sk_algorithms", "sk_programming", "sk_web_dev", "sk_system_design", "sk_eng_math"]
CORE_SKILLS = ["sk_eng_math", "sk_programming", "sk_thermo"]

PERSONA = """You role-play ONE synthetic undergraduate in a simulation of a learning-buddy app. Facts (never invent
names, phones, emails, roll numbers or real company names):
- First-year B.Tech Chemical Engineering, joined July 2026. Plain, casual English only: no Hindi or Hinglish words
  (no "yaar", "hai", "kya"). Short messages (1-3 sentences).
- Wants a software engineer (SDE) job at a product company after graduation; does DSA and coding on the side.
- Disciplined but anxious about exams: mid-sems and end-sems come first for him, and he gets stressed before them.
You write only what the student types into the chat. Return JSON {"message": "..."}."""


# ============================================================================================ onboarding answers
def onboarding_plan(w: Any) -> Callable[[Any, dict[str, Any]], tuple]:
    from onboarding.models import NONE, NOT_SURE, OTHER, SKIP, AnswerIn

    def opt(q: Any, pattern: str) -> Optional[str]:
        rx = re.compile(pattern, re.I)
        return next((o.value for o in q.options if rx.search(o.label) or rx.search(o.value)), None)

    def plan(q: Any, state: dict[str, Any]) -> tuple:
        qid = q.id
        A = lambda **kw: AnswerIn(question_id=qid, **kw)  # noqa: E731
        if qid == "consent_uploads":
            return "answer", A(selected=["no"]), "no", "supplied", "first year: nothing to upload"
        if qid in ("programme", "programme_confirm"):
            v = opt(q, r"BTECH_CHE|chemical")
            return "answer", A(selected=[v]) if v else A(selected=[OTHER], other_text="B.Tech Chemical Engineering"), \
                v, "supplied", ""
        if qid == "year_of_study":
            return "answer", A(selected=["1"]), 1, "supplied", ""
        if qid == "current_term":
            v = opt(q, r"2026-ODD")
            return "answer", A(selected=[v]) if v else A(selected=[OTHER], other_text="2026-ODD"), "2026-ODD", \
                "derived", ""
        if qid == "manual_courses":
            txt = "\n".join(w.template(1))
            return "answer", A(value=txt), txt, "derived", "semester-1 template courses, being taken now"
        if qid == "cpi":
            return "answer", A(selected=[NOT_SURE]), None, "unknown", "first semester: no CPI yet"
        if qid == "activities":
            v = opt(q, r"tech(nical)? club|coding")
            return "answer", A(selected=[v]) if v else A(selected=[NONE]), v, "supplied", ""
        if qid == "interests":
            sel = [x for x in (opt(q, r"coding"), opt(q, r"puzzles|maths")) if x]
            return "answer", A(selected=sel), sel, "supplied", ""
        if qid == "goal_mode":
            return "answer", A(selected=["know"]), "know", "supplied", ""
        if qid == "goal_text":
            t = "A software engineer (SDE) job at a product company after graduation"
            return "answer", A(value=t), t, "supplied", ""
        if qid in ("goal_confirm", "goal_candidates", "goal_choice"):
            v = opt(q, r"g_software_sde|software engineer \(sde\)") or opt(q, r"software engineer|\bSDE\b")
            if v:
                return "answer", A(selected=[v]), v, "supplied", ""
            return "answer", A(selected=[OTHER], other_text="Software engineer (SDE)"), None, "supplied", "not offered"
        if qid == "goal_category":
            return "answer", A(selected=["job"]), "job", "supplied", ""
        if qid == "job_role":
            v = opt(q, r"software|SDE")
            return "answer", A(selected=[v]) if v else A(selected=[OTHER], other_text="Software engineer"), v, \
                "supplied", ""
        if qid == "job_company_type":
            return "answer", A(selected=["product_tech"]), "product_tech", "supplied", ""
        if qid == "job_income":
            return "answer", A(selected=[SKIP]), None, "unknown", ""
        if qid == "hours_per_week":
            return "answer", A(selected=["5"]), 5, "supplied", "4 to 6 hours"
        if qid == "credit_cap":
            return "answer", A(selected=[NOT_SURE]), None, "unknown", ""
        if qid == "formats":
            sel = [x for x in ("hands_on", "worked_examples", "short_videos") if any(o.value == x for o in q.options)]
            return "answer", A(selected=sel), sel, "supplied", ""
        if qid == "excluded_subjects":
            return "answer", A(selected=[NONE]), None, "supplied", ""
        if qid == "blackouts":
            t = "Mid-semester and end-semester exam weeks: keep extra study light then"
            return "answer", A(value=t), t, "supplied", ""
        if qid == "goal_secondary":
            return "answer", A(selected=[NONE]), None, "supplied", "SDE only"
        if qid == "goal_hours":
            return "answer", A(selected=[SKIP]), None, "supplied", ""
        if qid == "target_window":
            return "answer", A(selected=["graduation"]), "graduation", "supplied", ""
        if qid == "commitment":
            return "answer", A(selected=["committed"]), "committed", "supplied", ""
        if qid == "skills_known":
            v = opt(q, r"programming")
            return "answer", A(selected=[v]) if v else A(selected=[NOT_SURE]), v, "supplied", ""
        if qid.startswith("skill_confidence:"):
            return "answer", (A(selected=["0.5"]) if any(o.value == "0.5" for o in q.options)
                              else A(selected=[NOT_SURE])), 0.5, "supplied", ""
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


# ============================================================================================ exam weeks
class Exams:
    """Mid-sem / end-sem weeks per term: the Calendar Object's institute events where the KB has them, otherwise
    synthetic ACADEMIC events added to the student's calendar (labelled)."""

    def __init__(self, j: U.Journey):
        self.j = j
        self.weeks: dict[str, dict[str, Any]] = {}

    def _found(self, term: str, kind: str, s: date, e: date) -> Optional[dict[str, Any]]:
        lo = datetime.combine(s - timedelta(days=10), dtime(0), IST)
        hi = datetime.combine(e + timedelta(days=10), dtime(23, 59), IST)
        rx = re.compile(r"mid" if kind == "MID" else r"end", re.I)
        for ev in self.j.w.orc.engines.calendar_events(self.j.sid, lo, hi):
            if ev.get("type") != "ACADEMIC":
                continue
            sub = str(ev.get("subtype") or "")
            if sub == f"{kind}_SEM_EXAM" or (sub == "" and rx.search(str(ev.get("title", ""))) and
                                             re.search(r"exam", str(ev.get("title", "")), re.I)):
                return ev
        return None

    def ensure(self, term: str) -> None:
        import seed_to_engines as S
        models = sys.modules["calendar_object.models"]
        d = U.term_dates(term)
        for kind in ("MID", "END"):
            s, e = d[kind]
            ev = self._found(term, kind, s, e)
            if ev is not None:
                st = datetime.fromisoformat(str(ev["start"]).replace(" ", "T"))
                en = datetime.fromisoformat(str(ev["end"]).replace(" ", "T"))
                self.weeks[f"{term}:{kind}"] = {"start": st.date().isoformat(), "end": en.date().isoformat(),
                                                "source": ev.get("source") or "institute (kb.academic_event)",
                                                "title": ev.get("title")}
                continue
            vf = datetime.combine(d["CLASSES"][0], dtime(0), IST).isoformat()
            title = f"{'Mid' if kind == 'MID' else 'End'} Semester Examination"
            raw = S._event(self.j.sid, f"acad_syn_{term}_{kind.lower()}", "ACADEMIC", title,
                           datetime.combine(s, dtime(0), IST), datetime.combine(e, dtime(23, 59, 59), IST),
                           subtype=f"{kind}_SEM_EXAM", all_day=True, busy="FREE", impact={"goal_hours_factor": 0.5},
                           source="ACADEMIC_SYNTHETIC", created_by="INSTITUTE", valid_from=vf)
            try:
                self.j.w.cal.service.store.create_event(models.CalendarEvent.model_validate(raw))
            except Exception as ex:  # noqa: BLE001
                if "exist" not in str(ex).lower():
                    self.j.rec.error(component="harness exam weeks", message=str(ex)[:400], exc=ex, severity="low")
            self.weeks[f"{term}:{kind}"] = {"start": s.isoformat(), "end": e.isoformat(),
                                            "source": "ACADEMIC_SYNTHETIC (projected; not in kb.academic_event)",
                                            "title": title}
        self.j.rec.write_json("exam_weeks.json", self.weeks)
        for k, v in self.weeks.items():
            if k.startswith(term):
                self.j.out(f"  - exam week {k}: {v['start']} to {v['end']} ({v['source']})")

    def start(self, term: str, kind: str) -> date:
        return date.fromisoformat(self.weeks[f"{term}:{kind}"]["start"])


# ============================================================================================ exam-focus checks
def check_exam_week_plan(j: U.Journey, ex: Exams, term: str, kind: str) -> None:
    """In the exam week the plan should lighten goal (SDE) time and the week's study should lean on the term's
    courses. Read from the current plan's per-week summaries and items."""
    p = j.plan()
    wp = p.get("weekly_plan") or {}
    s = ex.start(term, kind)
    weeks = {w.get("week"): w for w in wp.get("per_week") or []}
    iso = s.isocalendar()
    label = f"{iso[0]}-W{iso[1]:02d}"
    w = weeks.get(label)
    items = [i for i in wp.get("items") or [] if i.get("week") == label]
    goal_min = sum(i["minutes"] for i in items if str(i.get("stream", "")).startswith("GOAL"))
    course_min = sum(i["minutes"] for i in items if i.get("stream") in ("GRADUATION", "COURSE", "BACKLOG")
                     or i.get("kind") == "prep")
    detail = {"week": label, "in_plan_horizon": w is not None,
              "goal_hours_factor": (w or {}).get("goal_hours_factor"), "goal_minutes": goal_min,
              "course_or_prep_minutes": course_min, "items": len(items),
              "item_titles": [i.get("title") for i in items][:8]}
    j.rec.jsonl("exam_week_plans.jsonl", {"term": term, "kind": kind, **detail})
    if w is None:
        j.check(f"{term} {kind}-sem week is inside the plan horizon when asked", False, detail,
                {"severity": "low", "area": "planner horizon", "why": "the exam week is beyond the two-week plan",
                 "fix": "ask closer to the exam"})
        return
    j.check(f"{term} {kind}-sem week: goal (SDE) time is reduced (goal_hours_factor < 1)",
            (w.get("goal_hours_factor") or 1) < 1, detail,
            {"severity": "high", "area": "planner / exam weeks", "why": "the plan does not lighten goal study in the "
             "exam week", "fix": "the calendar's exam-week impact (goal_hours_factor) must reach the planner"})
    j.check(f"{term} {kind}-sem week: study leans on the term's courses (course or prep minutes >= goal minutes)",
            course_min >= goal_min, detail,
            {"severity": "high", "area": "planner / exam revision", "why": "exam-week study is mostly goal (SDE) "
             "material, not course revision", "fix": "exam weeks should schedule revision for the registered "
             "courses (course topics / prep blocks for the exam), not only lighten goal time"})


# ============================================================================================ capability probes
def study_blocks(j: U.Journey, start: datetime, end: datetime, statuses: tuple[str, ...] = ("SCHEDULED",)
                 ) -> list[Any]:
    models = sys.modules["calendar_object.models"]
    return [e for e in j.w.cal.service.store.query(j.sid, start, end, types=[models.EventType.STUDY_BLOCK],
                                                    include_seeds=False)
            if str(getattr(e, "status", "")).upper().split(".")[-1] in statuses]


def check_blocks_avoid(j: U.Journey, weekdays: set[int], h0: int, h1: int, days: int, name: str,
                       since: Optional[datetime] = None) -> None:
    """No study block overlaps h0-h1 on the given weekdays (0 = Monday): scheduled ones in the next `days` days, or,
    with ``since``, every block that was kept (scheduled, done or missed) from ``since`` to now. The forward check
    alone ran before the planner had placed the next weeks and passed while 35 blocks later clashed (harness H1)."""
    now = j.clock()
    blocks = (study_blocks(j, since, now, ("SCHEDULED", "DONE", "MISSED")) if since is not None
              else study_blocks(j, now, now + timedelta(days=days)))
    bad = [f"{b.start:%a %d %b %H:%M}-{b.end:%H:%M} {b.title}" for b in blocks
           if b.start.weekday() in weekdays and b.start.hour < h1 and (b.end.hour, b.end.minute) > (h0, 0)]
    j.check(name, not bad, {"blocks_in_window": len(blocks), "clashing": bad[:6]},
            {"severity": "high", "area": "calendar / constraints", "why": "study blocks are still placed in a weekly "
             "slot the student said is taken", "fix": "a stated recurring commitment must become a calendar "
             "constraint (busy recurring event) that the block placer respects"})


def active_memory(j: U.Journey) -> list[str]:
    return [e.text or "" for e in j.w.orc.persona.all(j.sid) if e.status == "ACTIVE"]


# ============================================================================================ the two semesters
def sem1(j: U.Journey, ex: Exams) -> None:
    j.heading("Semester 1 (2026-ODD): arrives, sets up SDE prep, first mid-sems and end-sems")
    ex.ensure("2026-ODD")
    j.at(date(2026, 7, 28), 21)
    j.say("introduce himself: first-year ChE who wants an SDE job; asks what to do this week",
          "Hi! I'm in first year Chemical Engineering but I want an SDE job later. What should I do this week?",
          expect={"names something concrete to study": r"(dsa|programming|coding|python|practice|video|calculus|min|"
                                                        r"probability|limits|derivativ|array|next up)"},
          label="intro", concern={"severity": "high", "area": "buddy / weekly plan",
                                  "why": "the first answer does not name anything to study",
                                  "fix": "F4 (open items) and the plan's first-week content"})
    j.say("asks to do 7 hours a week of coding / DSA on his own", "Can I do 7 hours a week of coding and DSA?",
          label="hours 5 -> 7")
    j.check("weekly hours set to 7", (j.student().preferences.hours_per_week or 0) == 7,
            j.student().preferences.hours_per_week,
            {"severity": "medium", "area": "preferences", "why": "the hours change did not land",
             "fix": "resolver PREF.update (F5)"})
    j.snapshot_plan("after 7 h")
    j.say("asks why the items in his plan this week are there", "Why are these things in my plan this week?",
          expect={"gives a reason": r"(because|goal|sde|gap|skill|need|so that|builds|towards)"}, label="explain plan",
          concern={"severity": "medium", "area": "buddy / plan explanation", "why": "no reason given for the "
                   "plan's items", "fix": "PLAN.explain over the items' reason_trace (gap skill -> goal)"})
    j.at(date(2026, 7, 30), 21)
    j.say("tells the buddy he has football practice Tue and Thu 6-8 pm and no study should go there",
          "I have football practice every Tuesday and Thursday from 6 to 8 pm, please don't put study then.",
          label="recurring commitment")
    j.at(date(2026, 8, 2), 20)
    check_blocks_avoid(j, {1, 3}, 18, 20, 14, "no study blocks on Tue/Thu 18:00-20:00 after the football message")
    j.at(date(2026, 8, 12), 20)
    j.sim_test("S1 diagnostic: programming + maths", ["sk_programming", "sk_eng_math"], 6)
    j.say("asks for a DSA quiz this Saturday at 5 pm", "Can you quiz me on DSA basics this Saturday at 5 pm?",
          label="book a test (engine disconnected)")
    j.at(date(2026, 8, 15), 17, 10)
    j.check("a booked test with the assessment engine disconnected is reported, not silently dropped", True,
            {"assessment_calls_refused_so_far": len(j.w.assess.attempts),
             "last": j.w.assess.attempts[-1] if j.w.assess.attempts else None})
    j.s.grow(prog=0.3, math=0.1)

    mid = ex.start("2026-ODD", "MID")
    j.at(mid - timedelta(days=6), 21)
    check_blocks_avoid(j, {1, 3}, 18, 20, 0, "five weeks on: no study block was placed on Tue/Thu 18:00-20:00",
                       since=datetime(2026, 7, 31, tzinfo=IST))
    j.say("mid-sems start next week; asks what to prioritise", "Midsems start next week. What should I prioritise?",
          expect={"names the mid-sem exams": r"(mid|exam)"}, label="midsem priorities",
          concern={"severity": "high", "area": "buddy / exam awareness", "why": "the reply ignores the mid-sem week",
                   "fix": "views name exam weeks (F7); the exam week must be in the calendar (REVIEW U4)"})
    j.say("asks to go lighter on SDE prep during mid-sems", "Please go lighter on SDE prep during midsems.",
          label="lighter during midsems")
    j.snapshot_plan("before mid-sems")
    check_exam_week_plan(j, ex, "2026-ODD", "MID")
    j.diligence = 0.4
    j.at(mid + timedelta(days=3), 21)
    j.say("is in the middle of mid-sems and stressed", "I'm in the middle of midsems and super stressed.",
          expect={"is supportive": r"(sorry|tough|hard|okay|breath|rest|you can|got this|one)"}, label="midsem stress",
          follow_up=False)
    j.at(mid + timedelta(days=8), 20)
    j.diligence = 0.8
    j.say("reports his mid-sem marks: maths 14/30, chemistry 20/30", "Got my midsem marks: maths 14 out of 30 and "
          "chemistry 20 out of 30. Maths went badly.", label="midsem marks")
    j.sim_test("S1 mid-sem (maths, simulated score)", ["sk_eng_math"], 10, difficulty=0.6)
    j.check("the buddy kept the reported mid-sem marks (memory)",
            any(re.search(r"(14|maths|math).{0,40}(30|mid)", (e.text or "") + json.dumps(e.value or {}), re.I)
                for e in j.w.orc.persona.all(j.sid) if e.status == "ACTIVE"),
            [e.text for e in j.w.orc.persona.all(j.sid) if e.status == "ACTIVE"][-6:],
            {"severity": "medium", "area": "memory / evidence", "why": "marks the student reported are not stored",
             "fix": "a reported exam mark should become a memory entry (and, self-declared, evidence)"})
    j.say("asks how to recover in maths before end-sems", "How do I recover in maths before endsems?",
          expect={"gives a maths plan": r"(math|calculus|practice|problem|revis)"}, label="maths recovery",
          concern={"severity": "medium", "area": "buddy / course support", "why": "no maths recovery advice",
                   "fix": "course topics for first-year maths in the KB; plan the weak course's topics"})
    j.at(mid + timedelta(days=12), 21)
    j.say("asks what he scored in his maths mid-sem", "What did I score in my maths midsem again?",
          expect={"recalls 14/30": r"\b14\b"}, label="memory recall: marks",
          concern={"severity": "medium", "area": "memory read path", "why": "a stored fact (the mid-sem mark) is "
                   "not recalled", "fix": "ASK_ME / memory questions should search persona memory (F-59)"})
    j.s.grow(math=0.3, prog=0.2)
    j.at(date(2026, 10, 15), 21)
    j.sim_test("S1 DSA practice", ["sk_dsa", "sk_programming"], 6)
    j.say("asks for a free online course for DSA, e.g. NPTEL", "Can you suggest a free online course for DSA, "
          "like something on NPTEL?", expect={"names a course or lecture": r"(nptel|course|lecture|week)"},
          label="open resource for DSA",
          concern={"severity": "medium", "area": "retrieval / resources", "why": "no open resource suggested for a "
                   "goal skill", "fix": "resource search over kb.nptel_course / kb.resource by skill (N3)"})

    end = ex.start("2026-ODD", "END")
    j.at(end - timedelta(days=7), 21)
    j.say("end-sems from next week; asks for a revision plan for maths and chemistry",
          "Endsems start next week. Can you make me a revision plan for maths and chemistry?",
          expect={"names the end-sem exams": r"(end|exam)", "talks about revision of the courses":
                  r"(math|chem|revis|course|mth|chm)"}, label="endsem revision plan",
          concern={"severity": "high", "area": "buddy / exam revision", "why": "no course revision plan before "
                   "end-sems", "fix": "an exam-revision view over the registered courses' topics"})
    j.say("asks to pause SDE prep until end-sems are over", "Pause my SDE prep until endsems are over.",
          label="pause SDE")
    j.snapshot_plan("before end-sems")
    check_exam_week_plan(j, ex, "2026-ODD", "END")
    j.diligence = 0.3
    j.at(end + timedelta(days=4), 22)
    j.diligence = 0.8
    j.at(date(2026, 11, 28), 12)
    j.close_term()
    j.at(date(2026, 11, 30), 20)
    j.say("asks to restart SDE prep now that end-sems are over", "Endsems are over. Let's restart my SDE prep.",
          label="resume SDE")
    j.snapshot_plan("2027-EVEN start")


def sem2(j: U.Journey, ex: Exams) -> None:
    j.heading("Semester 2 (2027-EVEN): programming course, second mid-sems and end-sems")
    ex.ensure("2027-EVEN")
    j.at(date(2027, 1, 11), 21)
    j.say("ESC111 (programming) started; asks how it helps SDE", "ESC111 programming started! How does it help "
          "with my SDE goal?", expect={"links the course to SDE": r"(sde|software|goal|programming|dsa)"},
          label="ESC111 and SDE",
          concern={"severity": "medium", "area": "buddy / course-goal link", "why": "the course is not linked to "
                   "the goal", "fix": "course -> skill map for ESC111 (sk_programming) in the explanation view"})
    j.s.grow(prog=0.6)
    j.sim_test("S2 programming check", ["sk_programming", "sk_dsa"], 6)
    j.at(date(2027, 1, 20), 21)
    j.say("asks what would change if he did a CS minor from second year", "What if I do a CS minor from second "
          "year? Would that fit with my credits?", expect={"addresses the minor": r"(minor|cs\d|credit)"},
          label="what-if: CS minor",
          concern={"severity": "medium", "area": "recommender / what-if", "why": "the minor question is not "
                   "answered (no what-if over minors)", "fix": "a WHAT_IF over the ingested minors with the credit check"})
    j.at(date(2027, 1, 26), 20)
    tomorrow = j.clock().date() + timedelta(days=1)
    t0 = datetime.combine(tomorrow, dtime(0), IST)
    before = study_blocks(j, t0, t0 + timedelta(days=1))
    j.say("asks to move tomorrow's study block to the morning", "Can you move tomorrow's study block to the "
          "morning? Evening is packed.", label="move a block")
    after = study_blocks(j, t0, t0 + timedelta(days=1))
    j.check("tomorrow's study blocks moved to the morning (start before 12:00)",
            bool(after) and all(b.start.hour < 12 for b in after),
            {"before": [f"{b.start:%H:%M} {b.title}" for b in before], "after": [f"{b.start:%H:%M} {b.title}" for b in after]},
            {"severity": "medium", "area": "calendar edits from chat", "why": "a direct move request did not move "
             "the block", "fix": "CAL.move for 'tomorrow's block' with a time-of-day target"})
    j.at(date(2027, 2, 12), 21)
    j.say("asks what's coming up", "What's coming up for me?",
          expect={"mentions the mid-sems": r"(mid|exam)"}, label="what's coming up",
          concern={"severity": "high", "area": "buddy / exam awareness", "why": "the mid-sem week (in the KB) is not "
                   "mentioned", "fix": "F7"})
    mid = ex.start("2027-EVEN", "MID")
    j.at(mid - timedelta(days=5), 21)
    j.say("mid-sems next week again; wants SDE prep light and a maths focus",
          "Midsems again next week. Keep SDE light and help me focus on maths.", label="midsem focus")
    j.snapshot_plan("before mid-sems (sem 2)")
    check_exam_week_plan(j, ex, "2027-EVEN", "MID")
    j.diligence = 0.4
    j.at(mid + timedelta(days=7), 21)
    j.diligence = 0.8
    j.sim_test("S2 mid-sem (maths + programming, simulated scores)", ["sk_eng_math", "sk_programming"], 10,
               difficulty=0.4)
    j.say("reports better marks this time", "Midsems went better this time, maths 21 out of 30!",
          label="midsem marks (sem 2)")
    j.say("asks the buddy to forget that maths went badly last semester", "You can forget that I said maths went "
          "badly last sem, I'm doing fine now.", label="memory forget")
    left = [t for t in active_memory(j) if re.search(r"(went badly|bad(ly)? in math|maths? .{0,20}bad)", t, re.I)]
    j.check("the 'maths went badly' memory is no longer active", not left, left,
            {"severity": "medium", "area": "memory forget", "why": "a forget request left the entry active (or "
             "retracted another one)", "fix": "forget should match the entry by meaning (F-58)"})
    j.at(date(2027, 3, 20), 21)
    j.say("asks whether the buddy remembers when his end-sems start", "Do you remember when my endsems start?",
          expect={"gives the end-sem date": r"(apr|april|26|end)"}, label="endsem date recall",
          concern={"severity": "medium", "area": "buddy / exam dates", "why": "the end-sem date is not given",
                   "fix": "exam weeks beyond 14 days should be answerable from the calendar (deadline view)"})
    j.sim_test("S2 DSA practice", ["sk_dsa", "sk_algorithms"], 6)
    j.s.grow(prog=0.4, math=0.2)  # DSA is in the prog area (no "dsa" theta)
    end = ex.start("2027-EVEN", "END")
    j.at(end - timedelta(days=6), 22)
    j.say("is stressed about end-sems and missed his blocks this week", "I'm really stressed about endsems and "
          "I missed all my study blocks this week.", label="endsem stress + missed")
    j.diligence = 0.2
    j.snapshot_plan("before end-sems (sem 2)")
    check_exam_week_plan(j, ex, "2027-EVEN", "END")
    j.at(end + timedelta(days=5), 21)
    j.diligence = 0.8
    j.at(date(2027, 5, 12), 12)
    j.close_term()
    j.at(date(2027, 5, 14), 20)
    j.say("asks how he is doing on the SDE goal after the first year", "First year done. How am I doing on my SDE "
          "goal?", expect={"reports SDE progress": r"(dsa|algorithm|programming|skill|progress|%|level|goal)"},
          label="year-1 SDE progress",
          concern={"severity": "medium", "area": "buddy / progress view", "why": "no SDE progress reported",
                   "fix": "goal-status view over the goal's requirement skills"})
    j.say("asks what the buddy knows about him", "What do you know about me? Quick summary please.",
          expect={"mentions SDE": r"(sde|software)", "mentions exams or marks": r"(exam|mid|end|marks|maths)"},
          label="what you know",
          concern={"severity": "medium", "area": "persona memory", "why": "the summary misses the goal or the exam "
                   "history", "fix": "Personalization Agent: store reported marks and exam habits"})


SEMS = [sem1, sem2]
# set by a variant journey that reuses this harness (simulation/journey_mba.py)
TITLE = "Two semesters: first-year ChE, goal SDE, exam-focused"
MODULE = "simulation.journey_sde"
RUN_PREFIX = "SDE"


# ============================================================================================ main
def onboarding(j: U.Journey) -> None:
    from simulation import profile_s1 as P1

    from .onboarding_driver import OnboardingDriver
    w, rec = j.w, j.rec
    j.heading("Onboarding (real OnboardingService)")
    P1.STUDENT_ID = "(new)"
    d = OnboardingDriver(w.svc, rec, label="sde-journey")
    view = d.start()
    view = d.run(w.svc.current(view.session_id), onboarding_plan(w), max_steps=80)
    row = w.svc.store.conn().execute("SELECT student_id FROM onboarding.session WHERE session_id = %s",
                                     (view.session_id,)).fetchone()
    w.sid = (row or {}).get("student_id")
    for line in d.md:
        j.out(line)
    j.check("onboarding committed and assigned a new synthetic student id", bool(view.done and w.sid),
            {"student_id": w.sid, "notice": getattr(view, "notice", None)},
            {"severity": "high", "area": "onboarding", "why": "onboarding did not commit", "fix": "see onboarding/"})
    if not w.sid:
        raise RuntimeError("onboarding did not produce a student")
    rep = w.svc.latest_report(w.sid) or {}
    ho = rep.get("handoff") or {}
    j.check("handoff built the first plan", bool(ho.get("plan_built")),
            {k: ho.get(k) for k in ("status", "plan_built", "plan_error", "last_error")},
            {"severity": "high", "area": "onboarding -> orchestrator", "why": "no plan after onboarding",
             "fix": "see handoff (D54 fixed the ChE slot case)"})
    st = j.student()
    goals = [(g.profile_ref, g.stream) for g in st.goals.active_goals]
    j.check("onboarding stored the SDE goal (g_software_sde)", any(g[0] == "g_software_sde" for g in goals), goals,
            {"severity": "high", "area": "onboarding goal mapping", "why": "the SDE goal was not stored",
             "fix": "goal resolver"})
    j.check("programme / year / term", (st.profile.programme_id, st.profile.current_year, st.profile.current_term)
            == (U.PROGRAMME, 1, "2026-ODD"), (st.profile.programme_id, st.profile.current_year, st.profile.current_term))
    rec.write_json("onboarding/profile_after_onboarding.json", {"profile": st.profile.model_dump(mode="json"),
                   "goals": st.goals.model_dump(mode="json"), "preferences": st.preferences.model_dump(mode="json"),
                   "mastery": st.mastery.model_dump(mode="json"), "report": rep})
    w.add_class_meetings(TERMS[0], list(st.profile.current_courses))
    j.snapshot_plan("after onboarding")
    j.snapshot_mastery("after onboarding")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog=MODULE)
    ap.add_argument("--run-id")
    ap.add_argument("--model", default="openai/gpt-5.4")
    ap.add_argument("--until", type=int, default=2, help="semesters to simulate (0 = onboarding only)")
    ap.add_argument("--scripted", action="store_true")
    ap.add_argument("--db", choices=["local", "supabase"], default="local")
    ap.add_argument("--resume", metavar="RUN_ID", help="continue an interrupted run: recorded LLM answers are "
                    "replayed from its llm_cache.jsonl, live calls start where it stopped")
    a = ap.parse_args(argv)
    if a.resume:
        sim_id = a.resume
        run_dir = ROOT / "simulation_runs" / sim_id
        if not (run_dir / "llm_cache.jsonl").exists():
            print(f"{run_dir} has no llm_cache.jsonl to resume from")
            return 2
        saved = json.loads((run_dir / "run_args.json").read_text(encoding="utf-8"))
        a.model, a.until, a.scripted, a.db = saved["model"], saved["until"], saved["scripted"], saved["db"]
        att = run_dir / "attempts"
        att.mkdir(exist_ok=True)
        n = len([p for p in att.iterdir() if p.is_dir()]) + 1
        dest = att / str(n)
        dest.mkdir()
        import shutil
        for p in list(run_dir.iterdir()):
            if p.name not in ("llm_cache.jsonl", "attempts", "run_args.json"):
                shutil.move(str(p), str(dest / p.name))
    else:
        sim_id = a.run_id or f"{RUN_PREFIX}_{datetime.now():%Y%m%d_%H%M%S}"
        run_dir = ROOT / "simulation_runs" / sim_id
        if run_dir.exists():
            print(f"{run_dir} exists; pick another --run-id (or --resume {sim_id})")
            return 2
        run_dir.mkdir(parents=True)
        (run_dir / "run_args.json").write_text(json.dumps({"model": a.model, "until": a.until,
                                                           "scripted": a.scripted, "db": a.db}), encoding="utf-8")
    db_url = U.use_local_db() if a.db == "local" else None
    from . import llm_cache as LC
    LC.CACHE = LC.ReplayCache(run_dir / "llm_cache.jsonl", replay=bool(a.resume))
    if a.resume:
        print(f"resuming {sim_id}: {LC.CACHE.loaded} recorded LLM answers to replay", flush=True)
    env_info = configure_env(a.model, "velona")
    os.environ["LLM_REASONING_EFFORT"] = "low"
    env_info["llm_routing"] = U.route_all_llms_to_velona()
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
                                     "harness_accommodations": [
                                         "class meetings on a synthetic 12-slot grid",
                                         "exam weeks missing from kb.academic_event added as ACADEMIC_SYNTHETIC"]})
    rec.write_json("config_snapshot.json", config_snapshot(env_info))
    install_db_trace(rec)
    U.install_llm_guard(rec)
    rec.write_text("transcript.md", f"# {TITLE} ({sim_id})\n\n"
                   f"LLM: `{os.environ['LLM_MODEL']}` via Velona (LiteLLM), every chat call. Embeddings: "
                   f"`{U.EMBED_MODEL}` on OpenRouter. Database: {'local Postgres' if a.db == 'local' else 'Supabase'}. "
                   "Assessment engine: disconnected; test and exam scores are simulated.\n")
    inner = LiteLLMBackend(os.environ["LLM_MODEL"], os.environ["LLM_API_KEY"], os.environ["LLM_API_BASE"],
                           os.environ.get("EMBEDDING_MODEL") or None, 90.0)
    backend = TracingBackend(inner, rec, provider="velona (LiteLLM)")
    rec.phase = "build"
    w = U.World(run_dir, rec, clock, backend)
    voice = U.StudentVoice(os.environ["LLM_MODEL"], os.environ["LLM_API_KEY"], rec, a.scripted, persona=PERSONA)
    j = U.Journey(run_dir, rec, clock, w, voice)
    j.watch_skills = SDE_SKILLS + CORE_SKILLS
    j.s.theta.update({"math": 0.2, "prog": -0.3, "core": 0.0, "comm": 0.3})
    ex = Exams(j)
    _say = j.say

    def say_and_mark(*args: Any, **kw: Any) -> Any:
        r = _say(*args, **kw)
        rec.write_json("progress.json", {"sim_time": clock().isoformat(), "phase": rec.phase, "turns": len(j.turns),
                                         "last_label": kw.get("label"), "student_id": w.sid,
                                         "llm_cache": LC.CACHE.stats() if LC.CACHE else None})
        return r

    j.say = say_and_mark  # type: ignore[method-assign]
    status = "completed"
    try:
        rec.phase = "onboarding"
        onboarding(j)
        for i, sem in enumerate(SEMS[:a.until]):
            rec.phase = sem.__name__
            before = j.term_i
            t0 = time.perf_counter()
            try:
                sem(j, ex)
            except U.BudgetExhausted as e:
                status = f"stopped: LLM budget exhausted at {U.LLM_GUARD['budget_out']['sim_time']}"
                j.out(f"\n**Run stopped: the LLM provider refused for lack of credit** (`{str(e)[:200]}`). "
                      "Everything after this point is not simulated.\n")
                print(f"[{sem.__name__}] {status}", flush=True)
                break
            except Exception as e:  # noqa: BLE001
                status = "completed_with_errors"
                rec.error(component=f"semester {i + 1}", message=f"{type(e).__name__}: {e}", exc=e, severity="high")
                j.out(f"\n**Semester {i + 1} broke:** `{type(e).__name__}: {str(e)[:300]}`\n")
                if j.term_i == before:
                    try:
                        end = U.term_dates(TERMS[before])["END"][1] + timedelta(days=3)
                        if datetime.combine(end, dtime(12), IST) > clock():
                            j.at(end, 12)
                        j.close_term()
                    except Exception as e2:  # noqa: BLE001
                        rec.error(component="close_term (recovery)", message=str(e2), exc=e2)
            print(f"[{sem.__name__}] {time.perf_counter() - t0:.0f}s; turns {len(j.turns)}; concerns "
                  f"{len(j.concerns)}", flush=True)
        rec.phase = "final"
        U.final(j)
    except Exception as e:  # noqa: BLE001
        status = "aborted"
        rec.error(component="journey", message=f"{type(e).__name__}: {e}", exc=e, severity="high")
        traceback.print_exc()
    rec.write_json("metadata.json", {"simulation_id": sim_id, "status": status, "ended_at": datetime.now().isoformat(),
                                     "student_id": w.sid, "sim_clock_end": clock().isoformat(), "counters": rec.counters,
                                     "llm_cache": LC.CACHE.stats() if LC.CACHE else None,
                                     "resume_hint": f"python -m {MODULE} --resume {sim_id}"})
    print(f"{sim_id}: {status}; student {w.sid}; {run_dir}")
    return 0 if status != "aborted" else 1


if __name__ == "__main__":
    raise SystemExit(main())
