"""Drives the real onboarding flow (onboarding/service.py, the same calls the HTTP API makes) as student S1.

The simulated student answers each question the service actually asks, from simulation/profile_s1.py only. An
unknown is answered "Not sure" or "Skip" where the question allows it; nothing is invented to make onboarding look
complete. Every question, the pre-seeded value and its provenance, the response, the validation outcome and the
database writes it caused are logged to onboarding/onboarding_events.jsonl and onboarding/onboarding_transcript.md.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable, Optional

from onboarding.models import NONE, NOT_SURE, OTHER, SKIP, AnswerIn

from . import profile_s1 as P
from .recorder import Recorder, now_wall

API = {"start": "POST /api/onboarding/sessions", "answer": "POST /api/onboarding/sessions/{id}/answers",
       "upload": "POST /api/onboarding/sessions/{id}/uploads/{kind}",
       "edit": "POST /api/onboarding/sessions/{id}/edit/{question_id}", "report": "GET /api/onboarding/sessions/{id}/report"}


def _opt(q: Any, pattern: str) -> Optional[str]:
    rx = re.compile(pattern, re.I)
    for o in q.options:
        if rx.search(o.label) or rx.search(o.value):
            return o.value
    return None


class Plan:
    """What S1 answers. Returns (kind, payload, seeded_value, provenance, note); kind in answer | upload."""

    def __init__(self, programme_mode: str = "true_programme"):
        self.programme_mode = programme_mode  # true_programme -> type BSBE; engine_proxy -> pick the CHE template

    def __call__(self, q: Any, state: dict[str, Any]) -> tuple[str, Any, Any, str, str]:
        qid = q.id
        A = lambda **kw: AnswerIn(question_id=qid, **kw)  # noqa: E731
        if qid == "consent_uploads":
            return "answer", A(selected=["yes"]), "yes", "inferred", "consent needed to read the resume built from supplied facts"
        if qid == "programme":
            if self.programme_mode == "engine_proxy":
                v = _opt(q, r"chemical|BTECH_CHE")
                return ("answer", A(selected=[v]), v, "derived",
                        "BSBE is not offered by the engine; the brief's CHE template is chosen as the engine proxy "
                        "(the real programme stays BSBE in the report)")
            v = _opt(q, r"Biological|BSBE")
            if v:  # kb.programme holds every UG programme since D48
                return "answer", A(selected=[v]), v, "supplied", "B.Tech BSBE"
            return ("answer", A(selected=[OTHER], other_text=P.SUPPLIED["programme"]), P.SUPPLIED["programme"],
                    "supplied", "BSBE is not in the option list; typed under Other")
        if qid == "year_of_study":
            return "answer", A(selected=["3"]), 3, "supplied", ""
        if qid == "current_term":
            v = _opt(q, r"2026-ODD")
            if v:
                return "answer", A(selected=[v]), v, "derived", "5th semester = 2026-ODD at the simulation date"
            return "answer", A(selected=[OTHER], other_text="2026-ODD"), "2026-ODD", "derived", "not offered; typed"
        if qid == "gradesheet_upload":
            return "answer", A(selected=[SKIP]), None, "unknown", "no gradesheet was supplied"
        if qid == "manual_courses":
            txt = P.manual_course_lines()
            return ("answer", A(value=txt), txt, "derived",
                    "BSBE:BT template sem 1-4 (completed, grades unknown) + sem 5 departmental courses (current)")
        if qid == "cpi":
            return "answer", A(value=P.SUPPLIED["cgpa"]), P.SUPPLIED["cgpa"], "supplied", ""
        if qid == "resume_upload":
            return "upload", ("s1_profile_resume.txt", P.RESUME_TXT.encode()), "resume from supplied facts", \
                "derived", "a plain-text resume written only from the brief's facts (no PII)"
        if qid in ("resume_confirm", "gradesheet_confirm"):
            return "answer", A(selected=["confirm"]), "confirm", "supplied", ""
        if qid == "activities":
            txt = "YouTube content creator (200k+ subscribers); designs and plays his own high-action games"
            sel = [v for v in (_opt(q, r"media|journalism"),) if v]
            return "answer", A(selected=sel + [OTHER], other_text=txt), {"picked": sel, "other": txt}, "supplied", ""
        if qid == "interests":
            txt = "High-action game design and game development; YouTube content creation"
            return "answer", A(selected=[OTHER], other_text=txt), txt, "supplied", \
                "only the supplied interests; no option was ticked on the student's behalf"
        if qid == "goal_mode":
            return "answer", A(selected=["know"]), "know", "supplied", ""
        if qid == "goal_text":
            t = "An SDE (software engineer) placement at a company like Google or Microsoft by the end of my 7th semester"
            return "answer", A(value=t), t, "supplied", ""
        if qid in ("goal_confirm", "goal_candidates"):
            v = _opt(q, r"software engineer|\bSDE\b|g_software_sde|software development")
            if v:
                return "answer", A(selected=[v]), v, "supplied", "the SDE goal"
            return "answer", A(selected=[OTHER], other_text="Software engineer (SDE)"), "SDE", "supplied", "not offered"
        if qid == "goal_category":
            return "answer", A(selected=["job"]), "job", "supplied", ""
        if qid == "job_role":
            v = _opt(q, r"software|SDE")
            return "answer", A(selected=[v] if v else [OTHER], other_text=None if v else "Software engineer"), v, "supplied", ""
        if qid == "job_company_type":
            return "answer", A(selected=["product_tech"]), "product_tech", "supplied", "Google / Microsoft"
        if qid == "job_income":
            return "answer", A(selected=[SKIP]), None, "unknown", ""
        if qid == "hours_per_week":
            t = "19 hours a week in total: 6 for SDE preparation and 13 for game development, game design and video editing"
            return "answer", A(selected=[OTHER], other_text=t), t, "supplied", \
                "the flow keeps one number; the 6/13 split can only be stated in words"
        if qid == "credit_cap":
            return "answer", A(selected=[NOT_SURE]), None, "unknown", ""
        if qid == "formats":
            return "answer", A(selected=[NOT_SURE]), None, "unknown", "format preferences were not supplied"
        if qid == "excluded_subjects":
            v = _opt(q, r"math")
            if v:
                return "answer", A(selected=[v]), v, "supplied", "hard exclusion: no mathematics"
            return "answer", A(selected=[OTHER], other_text="mathematics"), "mathematics", "supplied", ""
        if qid == "goal_hours":
            t = "6 for SDE, 13 for game design and video editing"
            return "answer", A(value=t), t, "supplied", "the supplied weekly split"
        if qid == "blackouts":
            t = "Skyesports game-design internship in the summer before my 7th semester (summer 2027)."
            return "answer", A(value=t), t, "supplied", "the internship"
        if qid == "goal_choice":
            v = _opt(q, r"software engineer|\bSDE\b|software development")
            if v:
                return "answer", A(selected=[v]), v, "supplied", ""
            return "answer", A(selected=[OTHER], other_text="Software engineer (SDE) placement"), "SDE", "supplied", ""
        if qid == "goal_secondary":
            picks = [v for v in (_opt(q, r"game"), _opt(q, r"creator|digital media|video|motion")) if v]
            if len(picks) == 2:
                return "answer", A(selected=picks), picks, "supplied", "game design and video editing / content"
            other = None if any("creator" in p or "G10" in p or "G16" in p for p in picks) else "video editing"
            if not picks and other:
                return "answer", A(selected=[OTHER], other_text="game design and video editing"), None, "supplied", ""
            return "answer", A(selected=picks + ([OTHER] if other else []), other_text=other), picks, "supplied", \
                "the second and third supplied tracks"
        if qid == "target_window":
            return "answer", A(selected=["one_year"]), "one_year", "derived", \
                "end of 7th semester (Nov-Dec 2027) is ~12-13 months away; 'within a year' is the closest option"
        if qid == "commitment":
            return "answer", A(selected=["committed"]), "committed", "supplied", ""
        if qid == "skills_known":
            return "answer", A(selected=[NOT_SURE]), None, "unknown", \
                "no supplied skill levels; the brief says not to assume programming or DSA proficiency"
        if qid.startswith("skill_confidence:"):
            return "answer", A(selected=[NOT_SURE]) if q.allow_not_sure else A(selected=["0"]), None, "unknown", ""
        if qid == "diagnostic_offer":
            v = _opt(q, r"^no$|not now|skip|no,") or ("no" if any(o.value == "no" for o in q.options) else None)
            if v is None:
                v = next((o.value for o in q.options if o.value != "yes"), q.options[-1].value)
            return "answer", A(selected=[v]), v, "policy", "assessment engine disabled for this simulation"
        if qid.startswith("diag:"):
            return "answer", A(selected=[SKIP]), None, "policy", "assessment engine disabled"
        if qid == "review":
            return "answer", A(selected=["build"]), "build", "supplied", ""
        # anything else: the least-assuming answer the question allows
        if q.allow_skip:
            return "answer", A(selected=[SKIP]), None, "unknown", "unplanned question: skipped"
        if q.allow_not_sure:
            return "answer", A(selected=[NOT_SURE]), None, "unknown", "unplanned question: not sure"
        if q.allow_none:
            return "answer", A(selected=[NONE]), None, "unknown", "unplanned question: none"
        return "answer", A(selected=[q.options[0].value]) if q.options else A(value=""), None, "forced", \
            "unplanned question with no neutral answer: first option"


class OnboardingDriver:
    def __init__(self, svc: Any, rec: Recorder, label: str = "main"):
        self.svc, self.rec, self.label = svc, rec, label
        self.session_id: Optional[str] = None
        self.views: list[Any] = []
        self.md: list[str] = []

    # ------------------------------------------------------------------ logging
    def _writes(self) -> int:
        return self.rec.counters.get("database_changes.jsonl", 0)

    def log(self, stage: str, question: Any, *, seeded: Any = None, provenance: str = "", response: Any = None,
            api: str = "", validation: Any = None, persistence: str = "", error: Any = None, note: str = "",
            writes: int = 0, ms: float = 0.0) -> None:
        q = question
        self.rec.jsonl("onboarding/onboarding_events.jsonl", {
            "onboarding_session_id": self.session_id, "label": self.label, "student_id": P.STUDENT_ID,
            "timestamp": now_wall(), "sim_time": self.rec.sim_now(), "stage": stage,
            "question_id": getattr(q, "id", None), "question": getattr(q, "prompt", q if isinstance(q, str) else None),
            "options": [o.label for o in getattr(q, "options", [])][:20], "pre_seeded_value": seeded,
            "provenance": provenance, "student_response": response, "validation": validation, "backend_api": api,
            "database_writes": writes, "persistence_status": persistence, "error": error, "note": note, "ms": ms})

    def say(self, line: str) -> None:
        self.md.append(line)
        self.rec.append_text("onboarding/onboarding_transcript.md", line + "\n")

    # ------------------------------------------------------------------ actions
    def call(self, stage: str, api: str, fn: Callable[[], Any], question: Any = None, **meta: Any) -> Any:
        w0, t0 = self._writes(), time.perf_counter()
        try:
            out = fn()
        except Exception as e:  # noqa: BLE001
            self.log(stage, question, api=api, error=f"{type(e).__name__}: {e}", writes=self._writes() - w0,
                     ms=round((time.perf_counter() - t0) * 1000, 1), validation="rejected", persistence="none", **meta)
            raise
        view = out[1] if isinstance(out, tuple) else out
        self.log(stage, question, api=api, writes=self._writes() - w0, ms=round((time.perf_counter() - t0) * 1000, 1),
                 validation=getattr(view, "notice", None) or "accepted",
                 persistence=f"{self._writes() - w0} row writes", **meta)
        return out

    def start(self, **kw: Any) -> Any:
        view = self.call("start", API["start"], lambda: self.svc.start(**kw), question="start session",
                         response=kw)
        self.session_id = view.session_id
        self.say(f"\n### Onboarding session `{view.session_id}` ({self.label})\n")
        return view

    def answer_one(self, view: Any, plan: Callable[[Any, dict[str, Any]], tuple]) -> Any:
        q = view.question
        state = (self.svc.store.session(view.session_id) or {}).get("state") or {}
        kind, payload, seeded, prov, note = plan(q, state)
        opts = "; ".join(o.label for o in q.options[:12])
        self.say(f"**[{q.step}] {q.prompt}**  \n_options:_ {opts or '(free answer)'}"
                 + ("  \n_extra choices:_ " + ", ".join(n for n, f in (("Other", q.allow_other), ("None", q.allow_none),
                                                                        ("Not sure", q.allow_not_sure), ("Skip", q.allow_skip)) if f)))
        if kind == "upload":
            fname, data = payload
            res, nv = self.call(q.step, API["upload"].replace("{kind}", q.upload_kind or "?"),
                                lambda: self.svc.upload(view.session_id, q.upload_kind, fname, data), question=q,
                                seeded=seeded, provenance=prov, response=f"upload {fname}", note=note)
            self.say(f"> S1 uploads `{fname}` ({prov}) -> {res.status}; redactions {res.redactions}; "
                     f"{len((res.extraction or {}).get('items') or [])} items extracted\n")
            return nv
        resp = payload.model_dump(exclude_none=True)
        nv = self.call(q.step, API["answer"], lambda: self.svc.answer(view.session_id, payload), question=q,
                       seeded=seeded, provenance=prov, response=resp, note=note)
        shown = payload.other_text or payload.value or payload.selected
        self.say(f"> S1: {shown!s:.600} _({prov}{'; ' + note if note else ''})_"
                 + (f"  \n> system: {nv.notice}" if nv.notice else "") + "\n")
        return nv

    def run(self, view: Any, plan: Callable[[Any, dict[str, Any]], tuple], max_steps: int = 80,
            on_blocked: Optional[Callable[[Any], Any]] = None) -> Any:
        """Answer until done. A refused commit ("Can't build the plan yet") goes to ``on_blocked``; without one the
        run stops there (the failure-case session must not retry the commit forever)."""
        for _ in range(max_steps):
            if view.done:
                return view
            view = self.answer_one(view, plan)
            self.views.append(view)
            if view.notice and view.notice.startswith("Can't build the plan yet"):
                if on_blocked is None:
                    return view
                view = on_blocked(view)
        return view

    def edit(self, question_id: str) -> Any:
        sid = self.session_id
        view = self.call("edit", API["edit"], lambda: self.svc.edit(sid, question_id), question=f"edit {question_id}")
        self.say(f"> S1 goes back to `{question_id}`\n")
        return view
