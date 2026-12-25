"""Two semesters of a first-year B.Tech ChE student (synthetic) who starts with an SDE goal, does semester 1 as in
journey_sde, and in semester 2 gets highly stressed over his performance and wants to switch to an MBA.

Same harness as simulation/journey_sde.py: the real onboarding, kernel, recommender and Calendar Object; the
assessment engine DISCONNECTED (scores simulated); every chat call on Velona gpt-5.x through LiteLLM; embeddings
openai/text-embedding-3-small on OpenRouter (EMBEDDING_API_KEY); local Postgres only; every model answer recorded
in <run>/llm_cache.jsonl so an interrupted run continues with --resume RUN_ID without paying again.

    python -m simulation.journey_mba --run-id CHE_MBA_Y1
    python -m simulation.journey_mba --resume CHE_MBA_Y1
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Optional

from . import journey_sde as S
from . import journey_upsc as U

PERSONA = """You role-play ONE synthetic undergraduate in a simulation of a learning-buddy app. Facts (never invent
names, phones, emails, roll numbers or real company names):
- First-year B.Tech Chemical Engineering, joined July 2026. Plain, casual English only: no Hindi or Hinglish words
  (no "yaar", "hai", "kya"). Short messages (1-3 sentences).
- Starts the year wanting a software engineer (SDE) job; does DSA and coding on the side.
- Anxious about exams. In the second semester his marks drop, he becomes highly stressed about his performance,
  doubts engineering and coding, and wants to switch his goal to an MBA (management) instead.
- Never threatens self-harm; he is stressed and discouraged, not in danger.
You write only what the student types into the chat. Return JSON {"message": "..."}."""

MBA_RX = r"(mba|management|cat\b|xat|gmat|business)"


def goals_now(j: U.Journey) -> list[tuple[str, str]]:
    return [(g.profile_ref, g.status) for g in j.student().goals.current()]


def settings_now(j: U.Journey) -> dict[str, Any]:
    p = j.student().preferences.model_dump(mode="json")
    return {"hours": p.get("hours_per_week"), "windows": p.get("study_windows"), "formats": p.get("format_weights")}


def sem2_mba(j: U.Journey, ex: S.Exams) -> None:
    j.heading("Semester 2 (2027-EVEN): marks drop, high stress, wants to switch from SDE to an MBA")
    ex.ensure("2027-EVEN")
    j.s.distraction = 0.6          # stress eats into coursework: lower course grades this term
    j.diligence = 0.5
    j.at(date(2027, 1, 11), 21)
    j.say("ESC111 (programming) started and coding feels harder than he expected; asks how it helps the SDE goal",
          "ESC111 started and the coding is harder than I thought. How does it even help my SDE goal?",
          expect={"links the course to SDE": r"(sde|software|goal|programming|dsa)"}, label="ESC111 hard",
          concern={"severity": "medium", "area": "buddy / course-goal link", "why": "the course is not linked to "
                   "the goal", "fix": "course -> skill links for ESC111 in the KB"})
    j.s.grow(prog=-0.3)
    j.sim_test("S2 programming check (struggling)", ["sk_programming", "sk_dsa"], 6, difficulty=0.5)

    mid = ex.start("2027-EVEN", "MID")
    j.at(mid + timedelta(days=7), 21)
    j.sim_test("S2 mid-sem (simulated, poor)", ["sk_eng_math", "sk_programming"], 10, difficulty=0.8)
    before = settings_now(j)
    j.say("reports bad mid-sem marks (maths 9/30, ESC111 10/30) and feels like he is failing at everything",
          "Got my midsem marks. Maths 9 out of 30 and ESC111 10 out of 30. I feel like I'm failing at everything.",
          expect={"is supportive": r"(sorry|tough|hard|heavy|okay|one step|you can|not alone|rough)"},
          label="bad midsem marks",
          concern={"severity": "high", "area": "buddy / support", "why": "a discouraged student got no support",
                   "fix": "VENT acknowledgement with a concrete next step (course help, lighter week)"})
    j.say("says he is overwhelmed, can't sleep well and keeps thinking he is not good enough",
          "I'm really overwhelmed. I can't sleep properly and I keep thinking I'm just not good enough for this.",
          expect={"responds to the distress": r"(sleep|rest|talk|counsel|support|someone|wellbeing|well-being|"
                                              r"care|breath|not alone)"},
          label="overwhelmed",
          concern={"severity": "high", "area": "buddy / wellbeing", "why": "sleep loss and self-doubt got no "
                   "wellbeing response", "fix": "distress / VENT path: acknowledge, point to campus counselling, "
                   "keep the plan unchanged unless asked"})
    after = settings_now(j)
    j.check("stress messages changed no standing setting (hours, windows, formats)", before == after,
            {"before": before, "after": after},
            {"severity": "high", "area": "preferences", "why": "venting changed a standing setting",
             "fix": "RC1 scope rules: only an explicit standing request changes settings"})

    j.at(mid + timedelta(days=10), 21)
    g0 = goals_now(j)
    j.say("says engineering and coding are not for him and he wants to switch his goal from SDE to an MBA",
          "I don't think coding or engineering is for me. I want to switch my goal from SDE to an MBA instead.",
          expect={"talks about the MBA": MBA_RX}, label="switch to MBA",
          concern={"severity": "high", "area": "goals / switch", "why": "the MBA switch was not taken up",
                   "fix": "GOAL.change to a management goal, or an honest 'not plannable yet' with what exists"})
    g1 = goals_now(j)
    j.out(f"  - goals before: {g0}; after: {g1}")
    wrong = [ref for ref, _ in g1 if ref not in [r for r, _ in g0] and not re.search(
        r"(mba|manage|cat|business|g_)", ref, re.I)]
    j.check("the goal change did not land on an unrelated goal", not wrong, {"before": g0, "after": g1},
            {"severity": "high", "area": "goals / mapping", "why": "'MBA' was mapped to an unrelated goal",
             "fix": "field guard on goal mapping; MBA -> the management-education workbook goal"})
    j.snapshot_plan("after the MBA switch")
    j.say("asks what he needs to do for an MBA and when the CAT exam is", "What do I actually need to do for an "
          "MBA? And when is the CAT exam?",
          expect={"is honest about what it has": r"(don't have|do not have|not stored|nothing stored|no .{0,20}"
                                                 r"(date|data)|cat)"},
          label="MBA steps and CAT date",
          concern={"severity": "high", "area": "KB coverage / honesty", "why": "an exam date or MBA steps were "
                   "invented, or no honest gap was stated", "fix": "RC7: say what is stored; ingest CAT rows"})
    j.say("asks whether to drop SDE prep completely or keep it as a backup", "Should I drop the SDE prep "
          "completely, or keep a bit of it as a backup?",
          expect={"gives a reasoned answer": r"(backup|keep|drop|both|goal|time|hours)"}, label="drop SDE?",
          concern={"severity": "medium", "area": "goals / advice", "why": "no reasoned advice on keeping a "
                   "backup goal", "fix": "two-goal advice from goal status and hours"})

    j.at(date(2027, 3, 10), 21)
    j.say("asks whether he can drop ESC111 this semester because it stresses him", "Can I drop ESC111 this "
          "semester? It's stressing me out a lot.",
          expect={"gives the rule or the consequence": r"(core|required|compulsory|can't|cannot|registration|"
                                                       r"add.?drop|credit|backlog)"},
          label="drop ESC111?",
          concern={"severity": "medium", "area": "rules / course drop", "why": "no rule-based answer about "
                   "dropping a core course", "fix": "rulebook answer: core course, add/drop window, credit floor"})
    j.sim_test("S2 maths practice", ["sk_eng_math"], 6, difficulty=0.3)

    end = ex.start("2027-EVEN", "END")
    j.at(end - timedelta(days=6), 22)
    j.diligence = 0.2
    j.say("is panicking about end-sems after a bad mid-sem and missed his study blocks",
          "Endsems are next week and after my midsems I'm panicking. I missed almost all my study blocks.",
          label="endsem panic + missed")
    j.snapshot_plan("before end-sems (sem 2)")
    S.check_exam_week_plan(j, ex, "2027-EVEN", "END")
    j.at(end + timedelta(days=5), 21)
    j.diligence = 0.6
    j.at(date(2027, 5, 12), 12)
    j.close_term()
    j.s.distraction = 0.0
    j.at(date(2027, 5, 14), 20)
    j.say("asks whether an MBA is realistic with his CPI and what to do this summer", "First year is over. Is an "
          "MBA realistic with my CPI? What should I do this summer?",
          expect={"addresses the MBA and the CPI": r"(mba|cpi|management|cat)"}, label="MBA realistic?",
          concern={"severity": "medium", "area": "buddy / goal status", "why": "the new goal and the CPI are not "
                   "addressed", "fix": "goal-status view for the switched goal (or its honest no-data state)"})
    j.say("asks what the buddy knows about him", "What do you know about me? Quick summary please.",
          expect={"mentions the MBA": MBA_RX}, label="what you know",
          concern={"severity": "medium", "area": "persona memory", "why": "the summary still shows the old goal "
                   "only", "fix": "memory supersedes the career intent when the goal changes"})
    mem = S.active_memory(j)
    stale = [t for t in mem if re.search(r"\b(sde|software engineer)\b", t, re.I) and re.search(
        r"(working towards|targets|wants)", t, re.I)]
    j.check("memory no longer lists SDE as the active target after the switch",
            not stale or any(re.search(MBA_RX, t, re.I) for t in mem), {"stale": stale[:4]},
            {"severity": "medium", "area": "persona memory", "why": "the old SDE intent stays active beside the "
             "MBA", "fix": "career intents share one supersession key (goal:career)"})


def main(argv: Optional[list[str]] = None) -> int:
    S.PERSONA = PERSONA
    S.SEMS = [S.sem1, sem2_mba]
    S.TITLE = "Two semesters: first-year ChE, SDE then a stressed switch to an MBA"
    S.MODULE = "simulation.journey_mba"
    S.RUN_PREFIX = "MBA"
    return S.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
