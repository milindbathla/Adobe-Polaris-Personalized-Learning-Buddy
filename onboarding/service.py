"""OnboardingService: the one API the HTTP router, the CLI and the tests use.

Each call loads the session, replays its live answers into state (flow.replay), acts, and saves. Time comes from the
injected clock (CLAUDE.md section 5). Nothing here makes a network call: the only I/O is Postgres.
"""
from __future__ import annotations

import re
import hashlib
import uuid
from datetime import datetime
from typing import Any, Callable, Optional

from orchestrator.contracts.schemas import clock_now, use_clock

from . import assess as A
from . import config as C
from . import documents as D
from . import flow as F
from . import gradesheet as GS
from . import resume as RS
from .commit import CommitError, commit
from .models import SKIP, AnswerIn, StepView, UploadResult
from .questions import Ctx, render, spec
from .store import OnboardingStore


class OnboardingError(ValueError):
    pass


def _answered(used: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"question_id": qid, "selected": a.selected, "value": a.value, "other_text": a.other_text}
            for qid, a in used.items() if qid != "review"]


class OnboardingService:
    def __init__(self, conninfo: str, *, clock: Optional[Callable[[], datetime]] = None,
                 cfg: Optional[dict[str, Any]] = None, rec_store: Any = None,
                 on_commit: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None,
                 event_sink: Optional[Callable[[dict[str, Any]], Any]] = None):
        """``on_commit``: the Personalize handoff, called with the stored assess.v1 report after a commit. Its
        result is recorded on the report; if it raises, the report stays pending for ``hand_off_pending``.
        ``event_sink``: receives each onboarding.event row (``deliver_events``), e.g. the orchestrator's bus."""
        self.conninfo = conninfo
        self.clock = clock
        self.cfg = cfg or C.thresholds()
        self.store = OnboardingStore(conninfo)
        self._rec = rec_store
        self.on_commit = on_commit
        self.event_sink = event_sink

    # ---------------------------------------------------------------- plumbing
    @property
    def rec(self) -> Any:
        if self._rec is None:
            from recommendation_system.src.pg_store import PgStore
            self._rec = PgStore(self.conninfo)
        return self._rec

    def close(self) -> None:
        self.store.close()
        if self._rec is not None:
            self._rec.close()

    def _now(self) -> datetime:
        with use_clock(self.clock):
            return clock_now()

    def _load(self, session_id: str) -> tuple[dict[str, Any], Ctx, dict[str, Any]]:
        s = self.store.session(session_id)
        if s is None:
            raise OnboardingError(f"no onboarding session {session_id}")
        ctx = Ctx(session_id=session_id, conn=self.store.conn(), kb=self.rec.load_kb(copy=False), cfg=self.cfg,
                  now=self._now())
        used = F.replay(ctx, self.store.live_answers(session_id))
        return s, ctx, used

    def _view(self, s: dict[str, Any], ctx: Ctx, used: dict[str, Any], notice: Optional[str] = None) -> StepView:
        q = None if s["status"] == "committed" else F.next_question(ctx, used)
        if q is not None and q.id == "review":
            q.context = {**q.context, "editable": _answered(used)}
        steps = C.flow()["steps"]
        step = q.step if q else ("review" if s["status"] != "committed" else "done")
        self.store.save_session(s["session_id"], ctx.now, current_step=step, state=ctx.state,
                                consent=ctx.state.get("consent") or {})
        return StepView(session_id=s["session_id"], step=step, question=q, done=q is None,
                        progress={"step_index": steps.index(step) + 1 if step in steps else len(steps),
                                  "steps": steps, "answered": len(used), "status": s["status"],
                                  # a committed session names its student, so a client whose commit reply was
                                  # lost can still bind to it
                                  **({"student_id": s["student_id"]} if s["status"] == "committed"
                                     and s.get("student_id") else {})},
                        notice=notice)

    # ---------------------------------------------------------------- API
    def start(self, student_id: Optional[str] = None, session_id: Optional[str] = None,
              new_student_id: Optional[str] = None) -> StepView:
        """``student_id``: re-onboard an existing student. ``new_student_id``: create the student under this id
        instead of the next allocated S5000+ id (a synthetic id the caller already uses, e.g. a persona); it must be
        free in both the student record and every onboarding session, so it can never overwrite a record.

        Restored (added in bb8751d, lost when c594eb7 replaced this file): POST /api/onboarding/sessions still
        passes it, so every session start through the API raised TypeError (test_onboarding_mount)."""
        sid = session_id or f"onb_{uuid.uuid4().hex[:12]}"
        now = self._now()
        if student_id is not None and new_student_id is not None:
            raise OnboardingError("give student_id (existing student) or new_student_id (new student), not both")
        if student_id is not None and self.rec.conn().execute(
                "SELECT 1 FROM student.student WHERE student_id = %s", (student_id,)).fetchone() is None:
            raise OnboardingError(f"no student {student_id}; start without a student id to create one")
        if new_student_id is not None:
            if not re.fullmatch(r"S\d{1,8}", new_student_id):
                raise OnboardingError(f"new student id {new_student_id!r} must look like S<digits>")
            taken = self.rec.conn().execute(
                "SELECT 1 FROM student.student WHERE student_id = %s UNION ALL "
                "SELECT 1 FROM onboarding.session WHERE student_id = %s LIMIT 1",
                (new_student_id, new_student_id)).fetchone()
            if taken is not None:
                raise OnboardingError(f"student id {new_student_id} is already taken; start with student_id to "
                                      "re-onboard that student")
            student_id = new_student_id
        self.store.create_session(sid, student_id, now)
        self.store.audit(sid, "student", "onboarding.start", "ok", now,
                         diff={"student_id": student_id, "new": new_student_id is not None})
        s, ctx, used = self._load(sid)
        return self._view(s, ctx, used)

    def current(self, session_id: str) -> StepView:
        s, ctx, used = self._load(session_id)
        return self._view(s, ctx, used)

    def answer(self, session_id: str, a: AnswerIn) -> StepView:
        s, ctx, used = self._load(session_id)
        if s["status"] == "committed":
            raise OnboardingError("this onboarding is complete; start a new session to change it")
        q = F.next_question(ctx, used)
        if q is None:
            raise OnboardingError("nothing to answer; the report is ready")
        if a.question_id != q.id and a.question_id in used:
            # a second send of a question already answered (a screen that had not caught up yet: the answer was slow
            # and the click was repeated) is not an error: the student sees the question that is next. It showed
            # "this screen asks interests, not activities" and asked activities again (S5009, 2026-12-10)
            return self._view(s, ctx, used, notice=None)
        if q.kind == "upload" and SKIP not in a.selected:
            raise F.AnswerError("upload the file through the upload call, or skip")
        ans = F.to_answer(q, a)
        if q.id == "gradesheet_confirm" and "fix" in ans.selected and not F.has_course_correction(ctx, ans.other_text):
            raise F.AnswerError(f"to correct it, {F.CORRECTABLE[q.id]}")
        if q.id in F.CORRECTABLE:
            earlier = next((x.other_text for x in self.store.live_answers(session_id)
                            if x.question_id == q.id and x.other_text), None)
            if earlier:
                ans.other_text = F.carry_corrections(earlier, ans.other_text or "")
        key = a.idempotency_key or f"{session_id}:{q.id}:{uuid.uuid4().hex[:8]}"
        if not self.store.put_answer(session_id, ans, key, ctx.now):
            return self._view(s, ctx, used, notice="already recorded")
        self.store.audit(session_id, "student", f"answer:{q.id}", "ok", ctx.now,
                         diff={"selected": ans.selected, "other_text": ans.other_text is not None,
                               "flags": ans.flags})
        s, ctx, used = self._load(session_id)
        if q.id in ctx.resolved:
            self.store.set_resolved(session_id, q.id, ctx.resolved[q.id])
        notice = None
        if q.id == "review" and ctx.state.get("review", {}).get("decision") == "build":
            return self._commit(s, ctx, used)
        if q.id == "review":
            notice = "Choose the answer you want to edit; the review comes back after it."
        elif q.id in ctx.reask and q.id in F.CORRECTABLE:
            notice = "I've applied your correction. Check the list again."
        elif q.id in ctx.reask:
            notice = "I couldn't match that exactly; here are the closest options for what you wrote."
        elif q.id == "diagnostic_offer" and (ctx.state.get("diagnostic") or {}).get("status") == "unavailable":
            # the student said yes but there is nothing to ask: say so, or the check silently never starts
            notice = ("The check could not run: the question bank has no validated questions for these skills yet. "
                      "They stay marked as not yet assessed.")
        return self._view(s, ctx, used, notice=notice)

    def answered(self, session_id: str) -> list[dict[str, Any]]:
        """The answers that currently apply: what the student can go back and edit."""
        return _answered(self._load(session_id)[2])

    def edit(self, session_id: str, question_id: str) -> StepView:
        """Go back to a question: its answer is invalidated (kept in history) and asked again; state after it is
        re-derived. Later answers stay unless their question no longer applies."""
        s, ctx, used = self._load(session_id)
        if s["status"] == "committed":
            raise OnboardingError("this onboarding is complete; start a new session to change it")
        n = self.store.invalidate_answers(session_id, [question_id], ctx.now)
        self.store.audit(session_id, "student", f"edit:{question_id}", "ok" if n else "noop", ctx.now)
        s, ctx, used = self._load(session_id)
        q = spec(question_id)
        view = self._view(s, ctx, used)
        if q is not None and F.applicable(question_id, ctx.state, used) and question_id not in used:
            view.question = render(ctx, q)
            view.step, view.done = view.question.step, False
        return view

    def upload(self, session_id: str, kind: str, filename: str, data: bytes) -> tuple[UploadResult, StepView]:
        s, ctx, used = self._load(session_id)
        if kind not in ("gradesheet", "resume"):
            raise OnboardingError("kind must be gradesheet or resume")
        if not (ctx.state.get("consent") or {}).get("uploads"):
            raise OnboardingError("uploads need consent first (answer the consent question)")
        dcfg = self.cfg["documents"]
        doc = D.read(filename, data, allowed=dcfg[f"{kind}_ext"], max_bytes=dcfg["max_bytes"])
        # per session: the id is the primary key, and two sessions may upload the same file
        upload_id = "up_" + hashlib.sha256(f"{session_id}:{kind}:{doc.sha256}".encode()).hexdigest()[:16]
        if not doc.readable:
            upload_id = self.store.put_upload(upload_id, session_id, kind, doc.sha256, doc.ext, doc.size, "unreadable", {},
                                  doc.redactions, ctx.now)
            res = UploadResult(upload_id=upload_id, kind=kind, status="unreadable", redactions=doc.redactions,
                               message=doc.message)
            return res, self._view(s, ctx, used, notice=doc.message)
        if kind == "gradesheet":
            ext = GS.parse_lines(doc.lines, self.cfg["evidence"]["grade_scale"])
            ext = GS.check_catalogue(ctx.conn, ext)
            if not ext.courses:
                ext.warnings.append("No course rows were recognised; you can type them instead.")
            extraction = ext.model_dump()
        else:
            lines = doc.lines
            first = next((i for i, ln in enumerate(lines) if RS._heading(ln)), 0)
            if first:  # the block above the first heading is the name and contact header
                doc.redactions["header_line"] = doc.redactions.get("header_line", 0) + first
                lines = lines[first:]
            extraction = RS.parse(ctx.conn, lines).model_dump()
        upload_id = self.store.put_upload(upload_id, session_id, kind, doc.sha256, doc.ext, doc.size, "extracted",
                                          extraction, doc.redactions, ctx.now)
        self.store.audit(session_id, "student", f"upload:{kind}", "ok", ctx.now,
                         diff={"upload_id": upload_id, "redactions": doc.redactions})
        res = UploadResult(upload_id=upload_id, kind=kind, status="extracted", extraction=extraction,
                           redactions=doc.redactions)
        qid = f"{kind}_upload"
        q = F.next_question(ctx, used)
        if q is not None and q.id == qid:
            self.store.put_answer(session_id, F.to_answer(q, AnswerIn(question_id=qid, value=upload_id)),
                                  f"{session_id}:{qid}:{upload_id}", ctx.now)
        elif qid in used:  # a replacement upload later in the flow: point the answer at the new file
            self.store.put_answer(session_id, F.Answer(question_id=qid, value=upload_id),
                                  f"{session_id}:{qid}:{upload_id}:{uuid.uuid4().hex[:6]}", ctx.now)
            self.store.invalidate_answers(session_id, [f"{kind}_confirm"], ctx.now)
        s, ctx, used = self._load(session_id)
        return res, self._view(s, ctx, used)

    def report(self, session_id: str) -> dict[str, Any]:
        s, ctx, used = self._load(session_id)
        rep = F.report(ctx)
        self.store.replace_claims(session_id, A.build_claims(ctx.conn, session_id, ctx.state, ctx.kb, ctx.cfg),
                                  ctx.now)
        return rep

    def pause(self, session_id: str) -> None:
        now = self._now()
        self.store.save_session(session_id, now, status="paused")
        self.store.audit(session_id, "student", "onboarding.pause", "ok", now)

    def resume(self, session_id: str) -> StepView:
        now = self._now()
        s = self.store.session(session_id)
        if s is None:
            raise OnboardingError(f"no onboarding session {session_id}")
        if s["status"] == "paused":
            self.store.save_session(session_id, now, status="active")
            self.store.audit(session_id, "student", "onboarding.resume", "ok", now)
        return self.current(session_id)

    # ---------------------------------------------------------------- commit
    def _commit(self, s: dict[str, Any], ctx: Ctx, used: dict[str, Any]) -> StepView:
        rep = F.report(ctx)
        claims = A.build_claims(ctx.conn, s["session_id"], ctx.state, ctx.kb, ctx.cfg)
        self.store.replace_claims(s["session_id"], claims, ctx.now)
        try:
            out = commit(self.store, self.rec, s, ctx.state, rep, self.cfg, ctx.now)
        except CommitError as e:
            self.store.invalidate_answers(s["session_id"], ["review"], ctx.now)
            self.store.audit(s["session_id"], "onboarding", "onboarding.commit", f"blocked: {e}", ctx.now)
            s, ctx, used = self._load(s["session_id"])
            return self._view(s, ctx, used, notice=f"Can't build the plan yet: {e}")
        rep["assumptions_and_conflicts"] = list(rep.get("assumptions_and_conflicts") or []) + list(out.get("notes") or [])
        rep["status"] = "complete" if not rep["handoff_conditions"] else "provisional"
        rep["student_id"] = out["student_id"]
        rep["commit"] = out
        rep["assessment_version"] = self.store.put_report(rep, s["session_id"], ctx.now)
        ctx.state["report"] = rep
        self.store.save_session(s["session_id"], ctx.now, student_id=out["student_id"], status="committed",
                                state=ctx.state, current_step="done")
        handoff = self._hand_off(rep, ctx.now)
        # the domain events of this commit go out now (after the handoff, so subscribers see the new memory); what
        # fails here is retried by the scheduler's sweep
        delivered = self.deliver_events(student_id=out["student_id"])
        notice = "Saved. Your plan can now be built from this starting point."
        if handoff.get("plan_built"):
            notice = "Saved. Your first plan is ready."
        return StepView(session_id=s["session_id"], step="done", done=True,
                        progress={"status": "committed", "student_id": out["student_id"],
                                  "assessment_id": rep["assessment_id"], "assessment_version": rep["assessment_version"],
                                  "handoff": handoff.get("status", "pending"), "events": delivered},
                        notice=notice)

    # ---------------------------------------------------------------- handoff to Personalize
    def _hand_off(self, rep: dict[str, Any], now: datetime) -> dict[str, Any]:
        if self.on_commit is None:
            return {"status": "pending"}
        aid, ver = rep["assessment_id"], rep["assessment_version"]
        try:
            res = self.on_commit(rep) or {}
        except Exception as e:  # noqa: BLE001  the commit stands; the sweep retries the handoff
            self.store.mark_handoff(aid, ver, now, error=f"{type(e).__name__}: {e}")
            self.store.audit(rep.get("commit", {}).get("session_id") or rep["assessment_id"].removeprefix("asm_"),
                             "onboarding", "onboarding.handoff", f"failed: {type(e).__name__}", now)
            return {"status": "pending", "error": type(e).__name__}
        self.store.mark_handoff(aid, ver, now, result=res)
        return {"status": "handed_off", **res}

    def hand_off_pending(self, limit: int = 20) -> list[dict[str, Any]]:
        """Retry reports whose handoff has not succeeded (called by the orchestrator's scheduler tick)."""
        out = []
        for row in self.store.pending_reports(limit):
            rep = dict(row["report"])
            rep["assessment_version"] = row["assessment_version"]
            out.append({"assessment_id": row["assessment_id"], **self._hand_off(rep, self._now())})
        return out

    def deliver_events(self, *, student_id: Optional[str] = None, limit: Optional[int] = None) -> dict[str, int]:
        """Hand undelivered onboarding.event rows to ``event_sink`` (D40). No sink: nothing happens, rows wait."""
        if self.event_sink is None:
            return {"delivered": 0, "failed": 0}
        ecfg = self.cfg["events"]
        return self.store.deliver_events(self.event_sink, self._now(), limit=limit or int(ecfg["batch"]),
                                         max_attempts=int(ecfg["max_attempts"]), student_id=student_id)

    def latest_report(self, student_id: str) -> Optional[dict[str, Any]]:
        """The newest committed assess.v1 report for a student, with its handoff record (None if never onboarded)."""
        row = self.store.latest_report(student_id)
        if row is None:
            return None
        return {**row["report"], "assessment_version": row["assessment_version"],
                "handoff": {"handed_off_at": row["handed_off_at"], **(row["handoff"] or {}),
                            "attempts": row["attempts"], "last_error": row["last_error"]}}
