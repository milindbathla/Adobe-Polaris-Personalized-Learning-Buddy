"""Onboarding as a conversation: one turn in, exactly one card out.

The deterministic engine (``onboarding.service.OnboardingService``, flow.yaml) still decides every question, its
order (the current flow) and what is stored. This layer only:

  * renders the engine's next question as a Card (cards.py), grouping the gradesheet upload and its typed fallback
    into one "Academic record details" card;
  * reads the student's input (a card answer, or free text typed in the composer) back into engine answers;
  * writes memory live after each answer (``Orchestrator.onboarding_progress``: provisional entries, confirmed at
    the final hand-off) and reports them as "Updated memory <slug>.md";
  * asks the LLM for the buddy's short line between cards (SP-ONB-ACK, through LiteLLM). The model only words the
    line; the student's answer goes inside DATA. Without a model, a template line is used.

The student id is allocated on the first turn and kept on the session, so live memory and the final commit
(``onboarding.commit``, which reuses a session's student id) are the same student.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel

from onboarding.models import NONE, NOT_SURE, OTHER, SKIP, AnswerIn, StepView

from .cards import Card, CardAnswer, CardField, CardOption, MemoryEvent, Turn

# the gradesheet upload and its typed fallback are one card (the "Academic record details" screen)
ACADEMIC = ("gradesheet_upload", "manual_courses")
TILE_QUESTIONS = {"activities"}          # multi-selects shown as captioned tiles
ICONS = {"gradesheet_upload": "document", "resume_upload": "resume", "activities": "people"}
TEXT_PLACEHOLDERS = {
    "manual_courses": "Department, entry year, CPI, courses you've finished, e.g. MTH101 A 2024-ODD",
    "goal_text": "e.g. a software engineering role, an MS in computer science",
}
_STOP = {"a", "an", "the", "to", "of", "and", "in", "on", "for", "is", "with", "be", "by", "i", "my", "you", "your",
         "wants", "prefers", "is"}


class OnboardingAck(BaseModel):
    text: str


SKILL_PATH = Path(__file__).resolve().parents[2] / "onboarding" / "skills" / "Assess_Agent_System_Prompt_onboarding.md"
_SKILL: list[str] = []


def assess_skill() -> str:
    """The Assess Agent's onboarding skill (the behavioural spec of onboarding), read once. It is the buddy
    lines' system context: tone, one question at a time, honest labels, never inventing facts."""
    if not _SKILL:
        try:
            _SKILL.append(SKILL_PATH.read_text(encoding="utf-8"))
        except OSError:
            _SKILL.append("")
    return _SKILL[0]


def parse_ranges(text: str, today: date) -> list[tuple[date, date]]:
    """Date ranges in a free-text answer ("15 to 22 Dec", "the week of 3 Jan", "2027-12-15"). Each comma or
    semicolon part is one range; a part with "week" spans 7 days. Parts with no date are ignored."""
    from orchestrator.dialogue.dates import parse_date_text

    def one(t: str) -> Optional[date]:
        d = parse_date_text(t, today)
        if d.value:
            return d.value
        named = {i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                          "nov", "dec"), 1) if re.search(rf"\b{m}", t, re.I)}
        # a passed or far date comes with candidates: the one in the month the student named
        hit = [o for o in d.options if o.month in named]
        return hit[0] if hit else (d.options[0] if d.options else None)
    out = []
    for part in re.split(r"[;,\n]| and ", text or ""):
        part = part.strip()
        if not part:
            continue
        m = re.split(r"\s+(?:to|till|until|through)\s+|\s*[-–]\s*(?=\d|[a-z])", part, maxsplit=1)
        if len(m) == 2:
            a, b = one(m[0]), one(m[1])
            if a is None and b is not None and re.fullmatch(r"\d{1,2}", m[0].strip()):
                a = b.replace(day=int(m[0].strip())) if 1 <= int(m[0].strip()) <= 28 else None
            if a and b and a <= b:
                out.append((a, b))
                continue
        week = re.search(r"\bweek\b", part, re.I)
        d = one(re.sub(r"^(the\s+)?week\s+(of|starting|from)\s+", "", part, flags=re.I))
        if d:
            out.append((d, d + timedelta(days=6) if week else d))
    return out


def _slug(text: str, n: int = 4) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in _STOP]
    return "-".join(words[:n]) or "note"


class OnboardingConversation:
    def __init__(self, service: Any, orchestrator: Any = None, llm: Any = None):
        """``service``: an OnboardingService; ``orchestrator``: for live memory (None: no live writes);
        ``llm``: a StructuredLLM for the buddy's lines (None or offline: template lines)."""
        self.svc = service
        self.orc = orchestrator
        self.llm = llm

    # ---------------------------------------------------------------- turns
    def start(self, session_id: Optional[str] = None) -> Turn:
        view = self.svc.start(session_id=session_id)
        sid = self._ensure_student_id(view.session_id)
        line = ("Hi! I'll ask a few short questions, one at a time, so I can plan around you. You can skip any of "
                "them or come back later.")
        return self._turn(view, sid, [line], [])

    def current(self, session_id: str) -> Turn:
        view = self.svc.current(session_id)
        return self._turn(view, self._ensure_student_id(session_id), [], [])

    def reply(self, session_id: str, text: str) -> Turn:
        """Free text typed in the composer ("Or reply directly…"), read against the open card."""
        view = self.svc.current(session_id)
        if view.done or view.question is None:
            return self._turn(view, self._ensure_student_id(session_id), [], [])
        t = (text or "").strip()
        if t.lower() in ("s", "skip"):
            return self.answer(session_id, CardAnswer(card_id=self._card_id(view), skip=True))
        if t.lower() in ("x", "later", "close"):
            return self.answer(session_id, CardAnswer(card_id=self._card_id(view), dismiss=True))
        q = view.question
        fid = q.id
        if q.kind in ("single", "multi", "confirm", "scale") and re.fullmatch(r"\s*\d+(\s*,\s*\d+)*\s*", t):
            sel = [x.strip() for x in t.split(",")]
            return self.answer(session_id, CardAnswer(card_id=self._card_id(view), answers={fid: {"selected": sel}}))
        if q.kind == "upload" and Path(t).expanduser().is_file():
            return self.answer(session_id, CardAnswer(card_id=self._card_id(view), answers={fid: {"file": t}}))
        if q.kind == "upload" and q.id == ACADEMIC[0]:
            # typed what they remember instead of uploading: the card's textarea
            return self.answer(session_id, CardAnswer(card_id=self._card_id(view),
                                                      answers={ACADEMIC[1]: {"text": t}}))
        return self.answer(session_id, CardAnswer(card_id=self._card_id(view), answers={fid: {"text": t}}))

    def answer(self, session_id: str, ans: CardAnswer) -> Turn:
        view = self.svc.current(session_id)
        sid = self._ensure_student_id(session_id)
        if view.done or view.question is None:
            return self._turn(view, sid, [], [])
        if ans.dismiss:
            self.svc.pause(session_id)
            return Turn(session_id=session_id, student_id=sid, card=None, progress={"status": "paused"},
                        lines=["No problem, we'll pick this up later. Your answers so far are saved."])
        asked = view.question
        try:
            view, said = self._apply(view, ans)
        except Exception as e:  # noqa: BLE001  the engine refused the answer: same card, with its message
            t = self._turn(self.svc.current(session_id), sid, [], [])
            t.error = str(e)[:300]
            return t
        events = self._remember(session_id, sid) if not view.done else []
        marks = self._mark_calendar(sid, said) if asked.id == "blackouts" and said not in ("", "skipped") else []
        line = self._ack(asked.prompt, said, view)
        lines = [line] if line else []
        if view.question is not None and view.question.id == "review":
            # the student has been through every question (answered or skipped): the record is written and the
            # hand-off builds the first plan and its study blocks now; "Build my plan" is no longer the gate
            view = self._walked_through(session_id, view)
            lines.append("You've been through every question, so I've built your first plan and put your study "
                         "blocks on the calendar. You can change any answer later.")
        t = self._turn(view, sid, lines, events)
        t.calendar_marks = marks
        return t

    def _walked_through(self, session_id: str, view: StepView) -> StepView:
        s, ctx, used = self.svc._load(session_id)
        return self.svc._commit(s, ctx, used)

    def _mark_calendar(self, sid: Optional[str], text: str) -> list[str]:
        """Live calendar marks: dates in the "can't study" answer become all-day unavailable events. Only the
        student's own dates are marked; study blocks are not written here (they come with the first plan)."""
        if self.orc is None or not sid:
            return []
        out = []
        for start, end in parse_ranges(text, self.svc._now().date()):
            tz = self.svc._now().tzinfo
            try:
                self.orc.engines.tool("calendar.create_event", {
                    "student_id": sid, "type": "MISC", "title": "Unavailable (told during onboarding)",
                    "start": datetime.combine(start, time(0, 0), tzinfo=tz).isoformat(),
                    "end": datetime.combine(end, time(23, 59), tzinfo=tz).isoformat(), "all_day": True,
                    "busy": "BUSY", "lock": "FLEXIBLE", "student_requested": True})
                out.append(f"unavailable {start:%d %b}" + (f" to {end:%d %b %Y}" if end != start else f" {start:%Y}"))
            except Exception:  # noqa: BLE001  a mark that fails is not worth stopping onboarding for
                continue
        return out

    # ---------------------------------------------------------------- engine mapping
    def _apply(self, view: StepView, ans: CardAnswer) -> tuple[StepView, str]:
        """Feed one card's answers to the engine. Returns the next view and the answer in words (for the ack)."""
        q = view.question
        sess = view.session_id
        if ans.skip:
            return self.svc.answer(sess, self._skip(q)), "skipped"
        if q.id == ACADEMIC[0]:  # the composite academic card
            a = ans.answers.get(ACADEMIC[0]) or {}
            if a.get("file"):
                p = Path(a["file"]).expanduser()
                _, nxt = self.svc.upload(sess, q.upload_kind or "gradesheet", p.name, p.read_bytes())
                return nxt, f"uploaded {p.name}"
            typed = (ans.answers.get(ACADEMIC[1]) or {}).get("text")
            nxt = self.svc.answer(sess, AnswerIn(question_id=q.id, selected=[SKIP]))
            if typed and nxt.question is not None and nxt.question.id == ACADEMIC[1]:
                return self.svc.answer(sess, AnswerIn(question_id=ACADEMIC[1], value=typed)), typed
            return nxt, "no gradesheet for now"
        a = ans.answers.get(q.id) or {}
        if q.kind == "upload":
            if a.get("file"):
                p = Path(a["file"]).expanduser()
                _, nxt = self.svc.upload(sess, q.upload_kind or q.id, p.name, p.read_bytes())
                return nxt, f"uploaded {p.name}"
            return self.svc.answer(sess, AnswerIn(question_id=q.id, selected=[SKIP])), "skipped"
        if q.kind == "text":
            text = a.get("text") or a.get("value")
            if not text:
                return self.svc.answer(sess, self._skip(q)), "skipped"
            return self.svc.answer(sess, AnswerIn(question_id=q.id, value=str(text))), str(text)
        if q.kind == "number":
            raw = a.get("value", a.get("text"))
            try:
                num = float(str(raw).strip())
                num = int(num) if num.is_integer() else num
                return self.svc.answer(sess, AnswerIn(question_id=q.id, value=num)), str(num)
            except (TypeError, ValueError):
                if raw and q.allow_not_sure and re.search(r"not sure|don'?t know", str(raw), re.I):
                    return self.svc.answer(sess, AnswerIn(question_id=q.id, selected=[NOT_SURE])), "not sure"
                raise ValueError("Please enter a number" + (", or say 'not sure'." if q.allow_not_sure else "."))
        # choice / multi / tiles / confirm
        keys = self._keys(q)
        selected = [keys.get(str(s), str(s)) for s in a.get("selected") or []]
        text = (a.get("text") or "").strip()
        if text and not selected:
            hit = self._match_label(q, text)
            if hit:
                selected = [hit]
            elif q.allow_other:
                selected = [OTHER]
            else:
                raise ValueError("Pick one of the options" + (", or type it in 'Something else'." if q.allow_other
                                                              else "."))
        labels = {o.value: o.label for o in q.options}
        labels.update({OTHER: text, NONE: "none", NOT_SURE: "not sure", SKIP: "skipped"})
        out = AnswerIn(question_id=q.id, selected=selected, other_text=text if OTHER in selected else None)
        return self.svc.answer(sess, out), ", ".join(labels.get(s, s) for s in selected)

    @staticmethod
    def _skip(q: Any) -> AnswerIn:
        if q.allow_skip:
            return AnswerIn(question_id=q.id, selected=[SKIP])
        if q.allow_not_sure:
            return AnswerIn(question_id=q.id, selected=[NOT_SURE])
        if q.allow_none:
            return AnswerIn(question_id=q.id, selected=[NONE])
        raise ValueError("This one can't be skipped: pick an option.")

    @staticmethod
    def _keys(q: Any) -> dict[str, str]:
        """Numbered keys as shown on the card: the options, then Not sure / None when the question allows them."""
        vals = [o.value for o in q.options] + ([NOT_SURE] if q.allow_not_sure else []) + \
            ([NONE] if q.allow_none else [])
        return {str(i): v for i, v in enumerate(vals, 1)}

    @staticmethod
    def _match_label(q: Any, text: str) -> Optional[str]:
        t = text.lower().strip()
        for o in q.options:
            if t == o.label.lower() or t == o.value.lower():
                return o.value
        starts = [o.value for o in q.options if o.label.lower().startswith(t) and len(t) >= 3]
        return starts[0] if len(starts) == 1 else None

    # ---------------------------------------------------------------- card rendering
    @staticmethod
    def _card_id(view: StepView) -> str:
        return f"{view.session_id}:{view.question.id}" if view.question else view.session_id

    def to_card(self, view: StepView) -> Optional[Card]:
        q = view.question
        if q is None:
            return None
        if q.id == ACADEMIC[0]:
            return Card(card_id=self._card_id(view), title="Academic record details", icon="document", fields=[
                CardField(field_id=q.id, kind="upload", upload_kind=q.upload_kind or "gradesheet",
                          prompt="Can you upload your gradesheet? If not, type what you remember.", skippable=True),
                CardField(field_id=ACADEMIC[1], kind="textarea", prompt="", skippable=True,
                          placeholder=TEXT_PLACEHOLDERS[ACADEMIC[1]])])
        keys = self._keys(q)
        label = {o.value: o for o in q.options}
        opts = []
        for k, v in keys.items():
            o = label.get(v)
            opts.append(CardOption(key=k, value=v, label=o.label if o else {NOT_SURE: "Not sure", NONE: "None"}[v],
                                   caption=str((o.detail or {}).get("caption", "")) if o else "",
                                   icon=str((o.detail or {}).get("icon", "")) if o else "",
                                   preselected=bool(o.preselected) if o else False))
        kind = {"single": "choice", "scale": "choice", "confirm": "confirm", "multi": "multi", "text": "textarea",
                "number": "number", "upload": "upload"}[q.kind]
        if kind == "multi" and q.id in TILE_QUESTIONS:
            kind = "tiles"
        f = CardField(field_id=q.id, kind=kind, prompt=q.prompt, options=opts if kind not in ("textarea", "number",
                                                                                               "upload") else [],
                      max_select=q.max_select, placeholder=TEXT_PLACEHOLDERS.get(q.id, ""),
                      upload_kind=q.upload_kind, min=q.min, max=q.max, something_else=bool(q.allow_other),
                      skippable=bool(q.allow_skip or q.allow_not_sure or q.allow_none), context=q.context or {})
        return Card(card_id=self._card_id(view), title=q.prompt, icon=ICONS.get(q.id, ""), fields=[f])

    def _turn(self, view: StepView, sid: Optional[str], lines: list[str], events: list[MemoryEvent]) -> Turn:
        if view.notice and view.notice not in lines:
            lines = lines + [view.notice]
        return Turn(session_id=view.session_id, student_id=(view.progress or {}).get("student_id") or sid,
                    lines=lines, memory_events=events, card=None if view.done else self.to_card(view),
                    done=view.done, progress=view.progress or {})

    # ---------------------------------------------------------------- student id, memory, buddy line
    def _ensure_student_id(self, session_id: str) -> Optional[str]:
        """The session's student id, allocated on the first turn (the commit reuses it)."""
        from onboarding.commit import allocate_student_id
        row = self.svc.store.conn().execute("SELECT student_id FROM onboarding.session WHERE session_id = %s",
                                            (session_id,)).fetchone()
        if row and row["student_id"]:
            return row["student_id"]
        sid = allocate_student_id(self.svc.store)
        self.svc.store.save_session(session_id, self.svc._now(), student_id=sid)
        return sid

    def _remember(self, session_id: str, sid: Optional[str]) -> list[MemoryEvent]:
        """Live memory: what the answers so far support, written provisional (confirmed at the plan build)."""
        if self.orc is None or not sid:
            return []
        try:
            rep = self.svc.report(session_id)
            rep["student_id"] = sid
            written = self.orc.onboarding_progress(rep)
        except Exception:  # noqa: BLE001  memory is best effort here; the final hand-off writes it in full
            return []
        return [MemoryEvent(entry_id=w["entry_id"], slug=_slug(w["text"]) + ".md", text=w["text"]) for w in written]

    def _ack(self, question: str, answer: str, nxt: StepView) -> str:
        next_q = nxt.question.prompt if nxt.question is not None else ""
        if self.llm is not None and getattr(self.llm, "available", False):
            try:
                # an onboarding turn is a turn: its own call budget (the kernel resets it per chat turn)
                if hasattr(self.llm, "start_turn"):
                    self.llm.start_turn()
                values = {"question": question, "answer": answer, "facts": "", "next_question": next_q}
                system = self.llm.prompts.render("SP-ONB-ACK", values)[0]
                skill = assess_skill()
                if skill:  # the onboarding skill first, then this call's own rules (they win on any conflict)
                    system = ("Skill: onboarding Assess Agent (follow its tone and rules; you are only writing the "
                              "short line between two questions, not running the flow).\n\n" + skill
                              + "\n\n---\n\n" + system)
                out, _log = self.llm.call("onb.ack", "SP-ONB-ACK", values, OnboardingAck, temperature=0.4,
                                          system_override=system,
                                          check=lambda o: None if 0 < len(o.text) <= 320 else "1 to 320 characters")
                if out is not None:
                    return out.text.strip()
            except Exception:  # noqa: BLE001  a model problem never blocks onboarding
                pass
        if answer in ("skipped", ""):
            return "That's fine, we can come back to it."
        return f"Got it: {answer}." if len(answer) <= 80 else "Got it."
