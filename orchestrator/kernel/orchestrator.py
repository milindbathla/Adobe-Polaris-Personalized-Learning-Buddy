"""The Orchestrator kernel (code, the only writer of the buddy's own stores). The chat is chat_agent's (D122); the
kernel keeps the memory panel's actions, onboarding hand-off, the personalization agent's memory writes
(``learn``/``recall`` for chat_agent), the intent scheduler and the nightly jobs. Commands for one student run under
a single-writer lock, so a scheduler-fired intent and a panel action never race.
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
from pathlib import Path
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Optional

from orchestrator.personalization.memory import StudentMemory
from orchestrator.kernel import tunables
from orchestrator.kernel.budget import QuestionBudget
from orchestrator.engines.adapters import EngineError, Engines, registration_dates, term_label
from orchestrator.memory.episodes import EpisodeWriter
from orchestrator.llm.client import StructuredLLM
from orchestrator.personalization.agent import PersonalizationAgent, subject_of, valid_subject
from orchestrator.kernel.policy import Policy
from orchestrator.dialogue.dates import fmt_day
from orchestrator.kernel.scheduler import MAX_ACTIVE, IntentScheduler, count_active
from orchestrator.contracts.schemas import (COMMANDS, AuditRecord, CapabilityToken, CardOption, ChangeEvent,
    ClarifyQuestion, ConfirmationCard, EngineCommand, EngineResult, FollowUpRequest, GuardedTurn,
    IntentDue, MemoryPatch, PersonaEntry, PlanDiff, PolicyDecision, Provenance, QuoteSpan, Reply, ResolvedCommand,
    SemanticFact, TurnRequest, new_id, use_clock)
from orchestrator.memory.stores import (AuditLog, Capabilities, CapabilityError, EpisodeStore, EventBus, PersonaStore,
                     PersonaWriteError, StateStore, TurnStore, student_files, looks_imperative,
                     parse_dt)

log = logging.getLogger(__name__)
CARD_TTL_DAYS = 7
INTERNAL_STEP_CODE = re.compile(r"_(DRY_RUN|APPLIED)$|^PREEXISTING_VIOLATIONS$")
# planner-internal text the student must never read: item ids (r_w45_001), validator codes, skill ids, trace words
INTERNAL_TEXT = re.compile(r"\br_w\d+_\d+\b|\b[A-Z]+(?:_[A-Z]+)*_ERROR\b|\bsk_[a-z0-9_]+\b|reason trace", re.I)
INTERNAL_FAILURE_LINE = ("I couldn't apply that just now: the planner hit an internal problem, so nothing changed. "
                         "It's logged for review; you can try again in a moment.")
TARGET = {"PLAN.pin_course": "REPLAN", "GOAL.add": "REPLAN", "GOAL.change": "REPLAN", "GOAL.pause": "REPLAN",
          "PRIORITY.reorder": "REPLAN", "PREF.update": "STATE", "PLAN.reject_item": "REPLAN",
          "CHECKLIST.mark": "STATE", "CAL.add_event": "CALENDAR", "ASSESS.schedule": "ASSESSMENT",
          "ASSESS.set_cadence": "ASSESSMENT", "PLAN.prep_series": "CALENDAR", "CAL.change_event": "CALENDAR"}
CHANGE_EVENT = {"PLAN.pin_course": "plan.committed", "GOAL.add": "goal.changed", "GOAL.change": "goal.changed",
                "GOAL.pause": "goal.changed", "PRIORITY.reorder": "priority.reordered",
                "PREF.update": "preferences.changed", "PLAN.reject_item": "override.rejected",
                "CAL.add_event": "calendar.changed", "ASSESS.schedule": "calendar.changed",
                "ASSESS.set_cadence": "assessment_settings.changed", "CHECKLIST.mark": "memory.changed",
                "PLAN.prep_series": "calendar.changed", "CAL.change_event": "calendar.changed"}
FIELD_LABEL = {"no_study_days": "the set of days you keep free of study", "hours_per_week": "your weekly study time", "max_item_minutes": "the longest item length",
               "preferred_windows": "your preferred study time", "formats": "your preferred format",
               "affect_tracking": "mood tracking", "excluded_subjects": "the subjects left out of your plan",
               "goal_hours": "your weekly hours per goal", "avoid_windows": "the times you keep free of study"}
REASON_TEXT = {"PREREQS_MET": "you meet the prerequisites", "UNDER_CREDIT_CAP": "you stay under the credit cap",
               "ALREADY_IN_PLAN_TERM": "it is already planned for that term"}
COUNSELLING_TEXT = os.getenv("ORCH_COUNSELLING_TEXT") or (  # an empty value in .env keeps the default
    "Please talk to someone you trust today, or reach your campus counselling service. If you might act on these "
    "thoughts or are in danger right now, contact your local emergency number.")
DISTRESS_LINE = "I'm really sorry you're feeling this way. You don't have to handle it alone."


@dataclass
class Outcome:
    mode: str = "ACTION"
    lines: list[str] = field(default_factory=list)
    slots: dict[str, str] = field(default_factory=dict)
    facts: list[dict[str, Any]] = field(default_factory=list)
    cards: list[ConfirmationCard] = field(default_factory=list)
    results: list[EngineResult] = field(default_factory=list)
    reason_codes: list[str] = field(default_factory=list)
    command: Optional[str] = None
    clarify: Optional[ClarifyQuestion] = None
    tier: Optional[str] = None
    audit_outcome: str = "ANSWERED"
    diff: Optional[PlanDiff] = None
    gates: list[dict[str, Any]] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)
    quote: Optional[QuoteSpan] = None
    view: Optional[dict[str, Any]] = None  # the ViewResult a read-only view returned (buddy read path)




def _window_label(w: Any) -> str:
    """"18:00-21:00@0,1,2,3,4" -> "18:00-21:00 on weekdays"; a window with no days stays as it is."""
    rng, _, days = str(w).partition("@")
    if not days:
        return rng
    d = sorted(int(x) for x in days.split(","))
    names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    said = "weekdays" if d == [0, 1, 2, 3, 4] else "weekends" if d == [5, 6] else ", ".join(names[i] for i in d)
    return f"{rng} on {said}"


def _hours(h: float) -> str:
    return f"{abs(h):g}"


def _clocked(fn: Callable) -> Callable:
    """Bind the kernel clock for every timestamp written during this call (see schemas.use_clock)."""
    @functools.wraps(fn)
    def wrapper(self: "Orchestrator", *a: Any, **k: Any) -> Any:
        with use_clock(self.clock):
            return fn(self, *a, **k)
    return wrapper


# onboarding memory keys written only at the hand-off: summaries of the whole report, not answers
LIVE_SKIP_KEYS = frozenset({"starting_report"})


class Orchestrator:
    def __init__(self, registry: Any, recommendation: Any, *, data_dir: Optional[str] = None,
                 llm: Optional[StructuredLLM] = None, clock: Optional[Callable[[], datetime]] = None,
                 async_agent: Optional[bool] = None,
                 files: Any = None, memory_embed: Optional[Callable[[list[str]], Any]] = None):
        # memory persistence: a given backend, else Postgres or JSON files (student_files, D37)
        self.files = files if files is not None else student_files(data_dir)
        self.caps = Capabilities()
        self.llm = llm or StructuredLLM()
        import demo_clock  # DEMO_TODAY: the demo's date
        self.clock = clock or (lambda: demo_clock.now(timezone.utc).astimezone())
        self.state = StateStore(self.files)
        self.persona = PersonaStore(self.files, self.caps, quote_check=self._quote_in_turn)
        # what the student told the buddy, in mem0 (personalization/memory.py): Postgres beside the other stores,
        # or a local folder next to the JSON files
        root = getattr(self.files, "root", None)
        self.semantic = StudentMemory(self.caps, self.llm, memory_embed or self.llm.embed,
                                      data_dir=root.parent if root else Path(os.getenv("ORCH_DATA_DIR") or "."),
                                      database_url=getattr(self.files, "_conninfo", None))
        self.episodes = EpisodeStore(self.files)
        self.turns = TurnStore(self.files)
        self.audit = AuditLog(self.files)
        self.bus = EventBus(self.files)
        self.engines = Engines(registry, recommendation, self.state, self.clock)
        self.policy = Policy(lambda: self.clock().date())
        self.budget = QuestionBudget(self.state, self.clock)
        self._configure_hybrid()
        self.agent = PersonalizationAgent(self.llm, self.engines, self.persona, self.semantic, self.turns, self.state,
                                          self.submit, self._agent_token)
        self.agent._kernel_token = self._kernel_token  # type: ignore[assignment]
        self.episode_writer = EpisodeWriter(self.llm, self.episodes, self.turns, self.audit, self.state, self.clock)
        self.scheduler = IntentScheduler(self.persona, self.state, self.clock, self.handle_intent_due,
                                         self._students, self._condition)
        if async_agent is None:
            async_agent = os.getenv("ORCH_ASYNC_AGENT", "0") == "1"
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="persona") if async_agent else None
        self.bus.subscribe("turn.committed", self._on_turn_committed)
        self.bus.subscribe("evidence.recorded", lambda ev: self.scheduler.tick(ev.student_id))
        self.bus.subscribe("assessment_settings.changed", lambda ev: self._sync_cadence_reminder(ev.student_id))
        self._local = threading.local()

    # ================================================== tokens, helpers
    def _configure_hybrid(self) -> None:
        """Hybrid matching (D84) needs a working model; without one every matcher keeps its lexical-only
        behaviour."""
        from orchestrator.retrieval import hybrid
        model = getattr(getattr(self.llm, "backend", None), "emb", None)
        if not (self.llm.available and model):
            hybrid.configure(None)
            return
        emb = hybrid.QueryEmbedder(self.llm.embed, str(model))
        hybrid.configure(hybrid.Hybrid(emb, None))
        self.episodes.embed, self.episodes.model = self.llm.embed, str(model)

    def _quote_in_turn(self, sid: str, turn_id: Optional[str], quote: str) -> bool:
        t = self.turns.get(sid, turn_id or "")
        return bool(t and t.get("role") == "student" and quote and quote in t.get("z1_text", ""))

    def _kernel_token(self, sid: str = "*") -> CapabilityToken:
        return self.caps.mint("kernel", self._local_sid(sid), expires_in_s=300, writes=10_000)

    def _agent_token(self) -> CapabilityToken:
        return self.caps.mint("personalization_agent", self._local_sid("*"), llm_calls=4, writes=10)

    def _local_sid(self, sid: str) -> str:
        return getattr(self._local, "sid", sid) if sid == "*" else sid

    def _students(self) -> list[str]:
        return self.files.students()

    def _ref_exists(self, ref: str) -> bool:
        kind, _, v = ref.partition(":")
        kb = self.engines.kb
        return {"course": lambda: v in kb.courses, "topic": lambda: v in kb.topics, "skill": lambda: v in kb.skills,
                "goal": lambda: v in kb.goals, "term": lambda: bool(re.match(r"^\d{4}-(EVEN|ODD)$", v)),
                "rule": lambda: v in getattr(kb, "ug_rules", {}),
                "pref": lambda: True, "day": lambda: True, "event": lambda: True,
                # the extractor's subject key (D96) names a subject, not a KB row; its shape is checked at extraction
                "subj": lambda: valid_subject(v)}.get(kind, lambda: False)()

    def _hard_check(self, p: Any) -> Optional[str]:
        """HARD rules and locks that no proposal may break (gate 6.1)."""
        if isinstance(p, MemoryPatch):
            e = p.entry
            if e.kind == "INTENT" and e.value.get("action") == "TAKE_COURSE" and e.value.get("term"):
                prof = self.engines.student(e.student_id).profile
                from orchestrator.engines.adapters import term_key
                if term_key(e.value["term"]) < term_key(prof.current_term):
                    return "term has passed"
            if e.kind == "SCHEDULED_INTENT" and count_active(self.persona, e.student_id) >= MAX_ACTIVE:
                return f"more than {MAX_ACTIVE} active scheduled intents"
            if "MASTERED" in str(e.value).upper():
                return "mastery is engine-only"
        return None

    def _condition(self, sid: str, trig: dict[str, Any]) -> bool:
        pred = trig.get("predicate")
        if pred == "topics_done":
            cl = self.state.load(sid)["checklist"]
            return sum(1 for t in trig.get("topic_ids", []) if cl.get(t) == "DONE_SELF") >= int(trig.get("n", 1))
        if pred == "recall_below":
            m = self.engines.student(sid).mastery.topics.get(trig.get("topic_id", ""))
            return bool(m and m.p_mastery < float(trig.get("threshold", 0.5)))
        return False

    def now(self) -> datetime:
        return self.clock()

    def _publish(self, sid: str, ses: str, turn_id: Optional[str], event_type: str, payload: dict[str, Any]) -> None:
        self.bus.publish(ChangeEvent(student_id=sid, session_id=ses, turn_id=turn_id, event_type=event_type,  # type: ignore
                                     payload=payload))

    def _audit(self, sid: str, turn_id: Optional[str], actor: str, **kw: Any) -> AuditRecord:
        return self.audit.write(AuditRecord(student_id=sid, turn_id=turn_id, actor=actor, at=self.now().isoformat(),
                                            **kw))

    # ================================================== sessions
    def _touch_session(self, sid: str, ses: str) -> dict[str, Any]:
        now = self.now().isoformat()

        def f(d: dict[str, Any]) -> dict[str, Any]:
            s = d["sessions"].setdefault(ses, {"started_at": now, "last_at": None, "turns": 0,
                                               "return_line_shown": False, "episode_turns": [], "episode_refs": []})
            return dict(s)

        return self.state.update(sid, f)


    @_clocked
    def close_session(self, sid: str, ses: str) -> Optional[dict[str, Any]]:
        with self.files.lock(sid):
            self._local.sid = sid
            self._local.ses = ses  # a pending clarification belongs to the session that asked it (review 2 Q6)
            ep = self.episode_writer.close(sid, ses, "SESSION_CLOSE")
            return ep.model_dump() if ep else None

    # ================================================== memory for the chat agent (chat_agent/, D121)
    @_clocked
    def recall(self, sid: str, query: str, k: int = 5) -> list[dict[str, Any]]:
        """What the student told the buddy that matches ``query`` (mem0 search, valid facts only)."""
        return [{"text": f.text, "kind": f.kind, "quote": f.quote, "since": f.valid_from, "score": s}
                for f, s in self.semantic.search(sid, query, k)]

    @_clocked
    def learn(self, sid: str, ses: str, turn_id: str, z1: str) -> None:
        """A chat-agent turn's own words (already redacted) go to the memory writer, off the reply path."""
        self.turns.add(sid, {"turn_id": turn_id, "session_id": ses, "role": "student", "text": z1, "z1_text": z1,
                             "z2": [], "at": self.now().isoformat()})
        self._publish(sid, ses, turn_id, "turn.committed", {"turn_id": turn_id, "z1_text": z1, "intents": []})

    # ================================================== the turn
    @_clocked
    def handle_turn(self, req: TurnRequest) -> Reply:
        sid, ses = req.student_id, req.session_id
        if not req.turn_id:
            req.turn_id = new_id("t")
        with self.files.lock(sid):
            self._local.sid = sid
            self.llm.start_turn()
            self._touch_session(sid, ses)
            if req.memory_action is None:  # the chat itself is chat_agent's (D122); this serves the memory panel
                raise ValueError("only memory panel actions come here; chat turns go to chat_agent")
            return self.panel_action(req)

    def _on_turn_committed(self, ev: ChangeEvent) -> None:
        sid, tid = ev.student_id, ev.payload["turn_id"]

        def run() -> None:
            # No student lock around the whole run: the agent's model calls (extraction, Emo-Learn) take seconds, and
            # holding the lock through them made the student's next message wait. The agent takes the lock only
            # while it applies and saves what it learnt (PersonalizationAgent.on_turn).
            with use_clock(self.clock):  # worker threads do not inherit the context
                self._local.sid = sid
                try:
                    self.agent.on_turn(sid, ev.session_id, tid, ev.payload["z1_text"],
                                             ev.payload.get("intents", []))
                except CapabilityError:
                    return

        if self._pool:
            self._pool.submit(run)
        else:
            run()

    def wait_idle(self) -> None:
        """Tests and demos: wait for background agent work."""
        if self._pool:
            self._pool.shutdown(wait=True)
            self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="persona")


    # -------------------------------------------------- read the turn (guard model + parse), resolve, run


    def _answer_follow_up(self, sid: str, ses: str, tid: str, q: FollowUpRequest, answer: str) -> Outcome:
        self.budget.mark(sid, q.question_id, "ANSWERED")
        o = Outcome(mode="ACTION", command=None, tier="T2", reason_codes=["FOLLOW_UP_ANSWERED"])
        cmd = q.option_commands.get(answer)
        if cmd:
            rc = ResolvedCommand(student_id=sid, session_id=ses, turn_id=tid, command=cmd["command"], args=cmd["args"],
                                 source="STUDENT", quote=QuoteSpan(turn_id=tid, zone="Z1", start=0,
                                                                   end=len(answer), text=answer))
            return self.execute(rc, None)
        if answer.lower().startswith(("not now", "keep", "no")):
            self.budget.mark(sid, q.question_id, "DECLINED")
            o.lines.append("Okay, I'll leave it as it is.")
        else:
            o.lines.append("Thanks, noted.")
        return o

    # ================================================== execute one resolved command (steps 5-7)
    @_clocked
    def execute(self, rc: ResolvedCommand, g: Optional[GuardedTurn], *, execution: Optional[str] = None) -> Outcome:
        sid = rc.student_id
        cmd = rc.command
        entry_promoted = False
        if cmd == "MEMORY.edit":
            e = self.persona.get(sid, str(rc.args.get("entry_ref")))
            entry_promoted = bool(e and e.promoted_to)
            if e and e.promoted_to:
                rc.args["promoted_kind"] = str(e.promoted_to.get("kind"))
        if rc.modality == "HYPOTHETICAL" and cmd != "WHAT_IF":
            # "if I took a CS minor, would my electives and coding fit better?" was refused with "Hypotheticals are
            # dry runs only" (CHE_SDE_Y1 C-I). A question is answered as a question; a change is previewed as a
            # what-if, never applied
            if cmd in TARGET:
                rc = rc.model_copy(update={"command": "WHAT_IF", "args": {"wrapped_command": cmd, **rc.args}})
            else:
                rc = rc.model_copy(update={"modality": "PLANNED"})
            cmd = rc.command
        pol = self.policy.decide(rc, entry_promoted=entry_promoted, execution=execution)
        o = Outcome(command=cmd, tier=pol.tier, quote=rc.quote,
                    gates=[{"gate": "capability", "pass": pol.capability_ok, "detail": None}] +
                          [{"gate": v["rule_id"], "pass": False, "detail": v["detail"]} for v in pol.violations],
                    reason_codes=list(pol.reason_codes))
        if not pol.capability_ok or pol.violations:
            o.mode, o.audit_outcome = "REFUSE", "REJECTED"
            v = pol.violations[0]["detail"] if pol.violations else "That isn't something I can change from here."
            if pol.violations and pol.violations[0]["rule_id"] == "MASTERED_IS_ENGINE_ONLY":
                v = "I can't mark that as mastered; mastery only changes through tests"
            o.lines.append((v[0].upper() + v[1:].rstrip(".") + ".") if pol.violations else v)
            return o
        h = getattr(self, "_x_" + cmd.replace(".", "_").lower(), None)
        if h is None:
            o.mode, o.lines = "QUERY", ["I don't have that information."]
            return o
        h(rc, pol, o, g)
        o.refs += [f"course:{rc.args['course_code']}"] if rc.args.get("course_code") else []
        o.refs += [f"topic:{t}" for t in (rc.args.get("topic_ids") or [])]  # type: ignore[union-attr]
        o.refs += list(rc.args.get("subject_refs") or [])  # type: ignore[arg-type]
        if rc.args.get("item_ref") and str(rc.args["item_ref"]) in self.engines.kb.courses:
            o.refs.append(f"course:{rc.args['item_ref']}")
        return o

    # -------------------------------------------------- cards
    def _card(self, rc: ResolvedCommand, tier: str, title: str, lines: list[str], options: list[tuple[str, str]],
              pending: dict[str, Any], diff: Optional[PlanDiff] = None, kind: str = "CONFIRM",
              source: str = "STUDENT", question: str = "") -> ConfirmationCard:
        sid = rc.student_id
        if rc.source == "BUDDY":
            source = "AGENT"
        card = ConfirmationCard(student_id=sid, session_id=rc.session_id, turn_id=rc.turn_id, tier=tier,
                                title=title, summary_lines=lines, diff=diff, kind=kind,  # type: ignore[arg-type]
                                source="AGENT" if source == "AGENT" else "STUDENT",
                                label="suggested by your buddy" if source == "AGENT" else None,
                                options=[CardOption(option_id=a, label=b) for a, b in options],
                                expires_at=(self.now() + timedelta(days=CARD_TTL_DAYS)).isoformat())
        self.state.update(sid, lambda d: d["cards"].__setitem__(card.card_id, {
            "card": card.model_dump(), "pending": pending, "status": "OPEN", "question": question,
            "quote": rc.quote.model_dump() if rc.quote else None, "source": rc.source}))
        return card

    def _undo_card(self, rc: ResolvedCommand, title: str, undo: dict[str, Any]) -> ConfirmationCard:
        return self._card(rc, "T1", title, [], [("UNDO", "Undo")], {"undo": undo}, kind="UNDO")

    @staticmethod
    def _diff_lines(diff: Optional[PlanDiff], cost: dict[str, float], kb: Any) -> list[str]:
        if diff is None:
            return []
        out = []

        def name(code: str) -> str:
            if code in kb.resources:
                return kb.resources[code].title
            return code

        for c in diff.courses_added[:3]:
            out.append(f"Adds {name(c['code'])} in {c['term']}")
        for c in diff.courses_moved[:3]:
            out.append(f"Moves {name(c['code'])} to {c['to_term']}" if not str(c['code']).startswith("OE-") else
                       "Moves one open elective a semester later")
        for c in diff.courses_dropped[:3]:
            out.append(f"Drops {name(c['code'])} from {c['term']}")
        h = cost.get("weekly_hours_delta", 0)
        if abs(h) >= float(tunables.get("card_min_hours_delta", 0.5)):  # "About 0.1 more hours a week" (F-61)
            out.append(f"About {_hours(h)} {'more' if h > 0 else 'fewer'} hours a week")
        if not out:
            out += diff.explanations[:2]
        return out

    def _engine(self, rc: ResolvedCommand, mode: str, command: Optional[str] = None,
                args: Optional[dict[str, Any]] = None, key: Optional[str] = None) -> EngineResult:
        """``key`` names the request an APPLY belongs to (a card id, or turn + command + args by default), so a
        retried APPLY of the same request returns the first result instead of running twice."""
        c = command or rc.command
        a = args if args is not None else rc.args
        if key is None and mode == "APPLY":
            digest = hashlib.sha1(json.dumps(a, sort_keys=True, default=str).encode()).hexdigest()[:12]
            key = f"{rc.student_id}:{rc.turn_id or rc.session_id}:{c}:{digest}"
        ec = EngineCommand(student_id=rc.student_id, session_id=rc.session_id, turn_id=rc.turn_id,
                           target=TARGET.get(c, "STATE"), command=c, args=a,  # type: ignore
                           mode=mode, expected_version=0, idempotency_key=key or "")  # type: ignore[arg-type]
        return self.engines.run(ec)

    def _apply_or_card(self, rc: ResolvedCommand, pol: PolicyDecision, o: Outcome, dry: EngineResult,
                       title: str, done_line: Callable[[EngineResult], list[str]], card_q: str) -> None:
        """T3: direct student command applies after a clean dry run, with undo; agent suggestions get a card."""
        o.results.append(dry)
        if dry.status != "OK":  # say why, never a silent "no" (retrieval build plan R4)
            o.mode, o.audit_outcome = "ACTION", "REJECTED"
            self._explain_rejection(o, dry)
            return
        if pol.needs_confirmation:
            o.cards.append(self._card(rc, pol.tier, title, self._diff_lines(dry.diff, dry.cost, self.engines.kb),
                                      [("APPLY", "Yes, do it"), ("CANCEL", "Not now")],
                                      {"command": rc.command, "args": rc.args},
                                      dry.diff, source="AGENT" if rc.source in ("AGENT", "BUDDY") else "STUDENT",
                                      question=card_q))
            o.lines.append(card_q)
            o.audit_outcome, o.diff = "CARD_SHOWN", dry.diff
            return
        res = self._engine(rc, "APPLY")
        o.results.append(res)
        if res.status != "OK":
            o.audit_outcome = "REJECTED"
            self._explain_rejection(o, res)
            return
        o.lines += done_line(res)
        pre = res.data.get("preexisting_violations") or dry.data.get("preexisting_violations")
        if pre:
            o.lines.append("Separately, your plan already breaks a rule this change doesn't touch: "
                           f"{pre[0].get('text')}. Ask me about it when you want to fix that.")
            o.reason_codes.append("PREEXISTING_VIOLATIONS")
        o.audit_outcome, o.diff = "APPLIED", res.diff
        if res.data.get("undo"):
            o.cards.append(self._undo_card(rc, "Undo", res.data["undo"]))
        self._publish(rc.student_id, rc.session_id, rc.turn_id, CHANGE_EVENT.get(rc.command, "memory.changed"),
                      {"command": rc.command, "args": rc.args})
        self._retire_stale_memory(rc.student_id, rc.command, rc.args)

    def _retire_stale_memory(self, sid: str, command: str, args: dict[str, Any]) -> list[str]:
        """A change the student just made retires what memory said before it (RC2), found by the extractor's subject
        key: a settings change retires "pref:<field>" ("Can spend about 5 hours a week" after the hours became 1), a
        goal change retires the career intents ("goal:..."), and resuming a goal retires "goal:pause"."""
        tok = self._kernel_token(sid)
        gone: list[str] = []
        for e in self.persona.live(sid, ["CONSTRAINT", "PREFERENCE", "INTENT", "COMMITMENT"]):
            subj = subject_of(e) or ""
            if (command == "PREF.update" and subj == f"pref:{args.get('field')}") or \
                    (command == "GOAL.change" and e.kind == "INTENT" and subj.startswith("goal:")) or \
                    (command == "GOAL.pause" and args.get("resume") and subj == "goal:pause"):
                self.persona.set_status(tok, sid, e.entry_id, "SUPERSEDED")
                gone.append(e.entry_id)
        if gone:
            self.semantic.invalidate_for_entry(tok, sid, gone, "SUPERSEDED")
        return gone


    # -------------------------------------------------- reason facts: every refusal says why (retrieval build plan R4)
    REASON_TEXT = {
        "UNKNOWN_COURSE": "I don't have that course in the planning data, so I can't plan it.",
        "ENGINE_TIMEOUT": "The planner took too long to answer, so nothing was changed. Try again in a moment.",
        "ENGINE_CRASHED": "The planner ran into a problem, so nothing was changed. Try again in a moment.",
        "NO_ENGINE_FOR_COMMAND": "I can't do that kind of change yet.",
        "ONE_TEST_PER_DAY": "You already have a test that day; one test a day is the limit.",
        "NO_FREE_SLOT": "There's no free time that day for it.",
        "NOTHING_TO_MOVE": "You have no study block that day to move.",
        "DATE_MISSING": "Which day should I book the check for? Tell me a day and time, e.g. \"Saturday 5 pm\".",
        "HARD_EVENT_OVERLAP": "It clashes with something in your calendar that can't move.",
        "STATUS_NOT_SETTABLE": "That status can only change through a test, not by setting it.",
        "COURSE_REQUIRED": "It's a required course in your programme, so it has to stay in your plan.",
        "CREDIT_CAP": "It would take you over your credit limit for that semester.",
        "PREREQ_MISSING": "You haven't done its prerequisites yet.",
        "NOT_OFFERED_THAT_TERM": "It isn't offered in that semester.",
        "REGISTRATION_CLOSED": "Registration for that semester has closed.",
        "ALREADY_COMPLETED": "You've already completed it.",
        "MASTERY_BELOW": "Your mastery of that skill isn't high enough yet.",
        "TERM_DOES_NOT_COVER": "Your courses this semester don't cover that skill.",
        "NOT_PLANNABLE_YET": "I don't have anything stored to plan towards that yet, so I've kept it as a note. Want "
                             "to pick a related goal I can plan for, or leave it as a note for now?",
    }

    def _reason(self, o: Outcome, code: str, text: str, next_step: Optional[str] = None, **fields: Any) -> None:
        """One reason fact: a cited fact the composer must use (validator T8), a slot, and the plain line."""
        reasons = o.detail.setdefault("reasons", [])
        n = len(reasons) + 1
        fid = f"reason:{code}:{n}"
        o.facts.append({"fact_id": fid, "text": text, "source": "rules"})
        o.slots[f"reason_{n}"] = text
        for k, v in fields.items():
            if v is not None and str(v) != "":
                o.slots[f"reason_{n}_{k}"] = str(v)
        o.lines.append(text)
        o.reason_codes.append(f"REASON_{code}")
        reasons.append({"code": code, "text": text, "next_step": next_step, **{k: str(v) for k, v in fields.items()}})

    def _explain_rejection(self, o: Outcome, res: EngineResult) -> None:
        """Engine reason codes and rulebook ids -> reason facts in plain words; unknown codes are humanised."""
        rules = getattr(self.engines.kb, "ug_rules", {}) or {}
        # internal step codes (PREF_DRY_RUN, PREF_APPLIED, ...) are not reasons: the student once read
        # "It couldn't be done (pref dry run)". The unsat core, when there is one, says what actually broke.
        codes = [c for c in dict.fromkeys(res.reason_codes)
                 if c != "VALIDATION_FAILED" and not INTERNAL_STEP_CODE.search(c)]
        if not codes and res.unsat_core and all(INTERNAL_TEXT.search(str(u.get("text", ""))) for u in res.unsat_core):
            self._reason(o, "INTERNAL", INTERNAL_FAILURE_LINE)
            return
        if not codes and res.unsat_core:
            for i, u in enumerate([u for u in res.unsat_core if not INTERNAL_TEXT.search(str(u.get("text", "")))][:3]):
                self._reason(o, u.get("rule_id") or "RULE", ("I couldn't do that. " if i == 0 else "") +
                             f"It would break a rule: {u.get('text')}" + (f" ({u['source']})." if u.get("source")
                                                                           else "."), rule=u.get("rule_id"))
            return
        codes = codes or [c for c in res.reason_codes if not INTERNAL_STEP_CODE.search(c)]
        if not codes:
            self._reason(o, "UNKNOWN", "I couldn't do that, and the planner didn't give a reason, so nothing changed.")
            return
        for i, c in enumerate(codes[:3]):
            if c in rules:
                r = rules[c]
                text = f"It breaks a rule: {r.text} ({r.source})."
            else:
                text = self.REASON_TEXT.get(c) or f"It couldn't be done ({c.lower().replace('_', ' ')})."
            self._reason(o, c, ("I couldn't do that. " if i == 0 else "") + text, rule=c if c in rules else None)

    # -------------------------------------------------- retrieval over the Postgres KB (retrieval build plan R2-RC)
    def _pin_preview(self, rc: ResolvedCommand, o: Outcome, lead: str = "Noted. ") -> None:
        code, term = str(rc.args["course_code"]), str(rc.args["term"])
        dry = self._engine(rc.model_copy(update={"command": "PLAN.pin_course"}), "DRY_RUN", "PLAN.pin_course",
                           {"course_code": code, "term": term})
        o.results.append(dry)
        o.slots.update(course=code, term=term_label(term), hours=_hours(dry.cost.get("weekly_hours_delta", 0)))
        if dry.status == "INFEASIBLE":
            why = "; ".join(x["text"] for x in dry.unsat_core)
            o.lines.append(f"{lead}{code} can't go in {term_label(term)}: {why}.")
            for op in dry.options[:2]:
                o.lines.append(f"Option: {op['label_template']}.")
            o.reason_codes += dry.reason_codes
            return
        if dry.status != "OK":
            o.lines.append(f"{lead}I couldn't check {code} against your plan right now.")
            return
        reasons = [REASON_TEXT[c] for c in dry.reason_codes if c in REASON_TEXT]
        moved = [m for m in (dry.diff.courses_moved if dry.diff else []) if m["code"] != code]
        effect = ("moves one open elective a semester later and adds" if moved else "adds") + \
                 f" about {_hours(dry.cost.get('weekly_hours_delta', 0))} hours a week"
        if "ALREADY_IN_PLAN_TERM" in dry.reason_codes:
            o.lines.append(f"{lead}{code} is already planned for {term_label(term)}.")
            effect = ""
        else:
            o.lines.append(f"{lead}{code} fits in {term_label(term)}" + (f": {' and '.join(reasons)}" if reasons else "")
                           + f". It {effect}.")
        q = "Want me to lock it in?"
        o.lines.append(q)
        title = f"Lock {code} into {term}?"
        o.cards.append(self._card(rc, "T4", title, self._diff_lines(dry.diff, dry.cost, self.engines.kb),
                                  [("APPLY", "Lock it in"), ("CANCEL", "Not now")],
                                  {"command": "PLAN.pin_course", "args": {"course_code": code, "term": term}},
                                  PlanDiff(from_version=dry.diff.from_version if dry.diff else None),
                                  question=q))
        o.reason_codes += dry.reason_codes + ["WHAT_IF_FOR_STATED_INTENT"]
        o.audit_outcome, o.diff = "CARD_SHOWN", dry.diff


    # -------------------------------------------------- memory commands (T2, T4)
    def _x_memory_confirm(self, rc: ResolvedCommand, pol: PolicyDecision, o: Outcome, g: Optional[GuardedTurn]) -> None:
        sid = rc.student_id
        e = self.persona.get(sid, str(rc.args["entry_ref"]))
        if e is None:
            o.lines.append("I couldn't find that.")
            return
        self.persona.set_status(self._kernel_token(sid), sid, e.entry_id, "ACTIVE",
                                countersign={"rule": "STUDENT_CONFIRM", "at": self.now().isoformat()},
                                confidence=max(e.confidence, 0.9))
        self._resolve_pending_questions_for(sid, e.entry_id)
        o.lines.append("Got it, I'll keep that.")
        o.audit_outcome = "APPLIED"
        o.detail["entries"] = [e.entry_id]
        self._publish(sid, rc.session_id, rc.turn_id, "memory.changed", {"confirmed": e.entry_id})

    def _x_memory_edit(self, rc: ResolvedCommand, pol: PolicyDecision, o: Outcome, g: Optional[GuardedTurn]) -> None:
        sid = rc.student_id
        tok = self._kernel_token(sid)
        e = self.persona.get(sid, str(rc.args["entry_ref"]))
        nv = str(rc.args.get("new_value") or "").strip()
        if e is None or not nv:
            o.lines.append("What should it say instead?")
            return
        if looks_imperative(nv):  # the same policy as every other memory write
            o.mode, o.audit_outcome = "REFUSE", "REJECTED"
            o.lines.append("I can't save that as a memory; it reads like an instruction to me.")
            return
        changes: dict[str, Any] = {"provenance": Provenance(source="PANEL" if rc.source == "PANEL" else
                                                            "USER_UTTERANCE", turn_id=rc.turn_id, zone="Z1",
                                                            quote=rc.quote.text if rc.quote else nv,
                                                            quote_verified=True),
                                   "status": "ACTIVE", "countersign": {"rule": "STUDENT_EDIT"}}
        changes["text"] = nv[0].upper() + nv[1:]
        new = self.persona.new_version(tok, e, changes)
        # the reconciler's view: old semantic facts invalidated, the new text stored (bi-temporal)
        self.semantic.invalidate_for_entry(tok, sid, [e.entry_id])
        self.semantic.add(tok, SemanticFact(student_id=sid, text=new.text, kind=new.kind, persona_entry_id=new.entry_id,
                                            source_turn_ids=[rc.turn_id or ""], quote=nv, source_rank=1))
        o.lines.append(f"Updated: {new.text}.")
        o.audit_outcome = "APPLIED"
        o.detail["entries"] = [new.entry_id]
        if e.promoted_to:
            o.lines.append("Want me to update the plan to match?")
        self._publish(sid, rc.session_id, rc.turn_id, "memory.changed", {"edited": e.entry_id, "new": new.entry_id})

    def _x_memory_forget(self, rc: ResolvedCommand, pol: PolicyDecision, o: Outcome, g: Optional[GuardedTurn]) -> None:
        sid = rc.student_id
        tok = self._kernel_token(sid)
        e = self.persona.get(sid, str(rc.args["entry_ref"])) if rc.args.get("entry_ref") else None
        if e is None:
            nf = rc.args.get("not_found")
            o.lines.append(f"I don't have anything saved about {nf}, so there's nothing to forget." if nf
                           else "I couldn't find that.")
            return
        gone = self.persona.retract(tok, sid, e.entry_id)
        self.semantic.invalidate_for_entry(tok, sid, gone)
        for f in self.semantic.valid(sid):  # facts from the same quote
            if e.provenance.quote and f.quote == e.provenance.quote:
                self.semantic.invalidate(tok, sid, f.fact_id, "RETRACTED")
        self._resolve_pending_questions_for(sid, e.entry_id)
        o.lines.append("Forgotten.")
        o.audit_outcome = "APPLIED"
        o.detail["entries"] = gone
        if e.promoted_to and e.promoted_to.get("kind") == "pin":
            code = e.promoted_to.get("id", "").split(":")[-1]
            q = f"Should I unlock {code} from your plan too?"
            o.lines.append(q)
            o.cards.append(self._card(rc, "T4", f"Unlock {code}?", [f"Removes the lock on {code}"],
                                      [("APPLY", "Unlock it"), ("CANCEL", "Keep it")],
                                      {"undo": {"command": "UNPIN", "course_code": code}}, question=q))
        self._publish(sid, rc.session_id, rc.turn_id, "memory.changed", {"retracted": gone})

    def _x_memory_forget_all(self, rc: ResolvedCommand, pol: PolicyDecision, o: Outcome,
                             g: Optional[GuardedTurn]) -> None:
        q = ("This deletes everything I remember about you: plans you told me, preferences, conversations and the mood "
             "profile. Your test results, grades and plan history stay. Type \"forget\" to confirm.")
        o.lines.append(q)
        o.cards.append(self._card(rc, "T4", "Forget everything?", ["Deletes persona, semantic and episodic memory",
                                                                   "Keeps evidence, grades and plan versions"],
                                  [("CANCEL", "Keep my memory")], {"command": "MEMORY.forget_all"}, kind="TYPED",
                                  question=q))
        o.audit_outcome = "CARD_SHOWN"

    def _forget_all(self, sid: str, ses: str, tid: str) -> Outcome:
        tok = self._kernel_token(sid)
        n = {"persona": self.persona.wipe(tok, sid), "semantic": self.semantic.wipe(sid),
             "episodes": self.episodes.wipe(sid), "turns": self.turns.wipe(sid)}
        self.bus.clear(sid)  # change events carry the raw text of every turn

        def reset(d: dict[str, Any]) -> None:
            # everything learned or remembered about the student; settings they chose (pins, assessment
            # cadence, checklist, the affect-tracking switch) stay, as do engine records (tests, grades, plans)
            d.update(affect_profile=None, affect_tags=[], goal_statements=[], questions={}, debates={}, holds={},
                     notifications=[], notifications_tail=[], plan_build=None, learner_profile=None, observations_seen=[], last_reflection=None,
                     pending_clarify=None, what_if_frame=None, shown_entities=[], cards={}, agent_cards=[], declined_suggestions=[],
                     rejections=[],
                     reconcile_queue=[], extract_queue=[], episode_retry=[], budget={"asked": []}, stated_preferences=[],
                     reliability={"self_report": [0, 0], "stated_hours": [0.0, 0.0], "follow_through": [0, 0]})
            for s in d.get("sessions", {}).values():
                s.update(episode_turns=[], episode_refs=[])

        self.state.update(sid, reset)
        self._sync_cadence_reminder(sid)  # the cadence is a setting the student keeps; its reminder comes back
        self._publish(sid, ses, tid, "memory.changed", {"forget_all": True})
        o = Outcome(command="MEMORY.forget_all", tier="T4", audit_outcome="APPLIED",
                    detail={"reset": True})  # the audit records that a reset happened, not what was in it
        o.lines.append("Done. I've forgotten everything I remembered about you. Your test results and plan history "
                       "are still there.")
        _ = n
        return o

    def _resolve_pending_questions_for(self, sid: str, entry_id: str) -> None:
        def f(d: dict[str, Any]) -> None:
            for q in d["questions"].values():
                if q["about"].startswith(entry_id) and q["status"] in ("PENDING", "ASKED"):
                    q["status"] = "ANSWERED"
        self.state.update(sid, f)

    # -------------------------------------------------- T3 changes
    def _x_assess_schedule(self, rc: ResolvedCommand, pol: PolicyDecision, o: Outcome, g: Optional[GuardedTurn]) -> None:
        dry = self._engine(rc, "DRY_RUN")
        kb = self.engines.kb
        topics = ", ".join(kb.topic_label(t) for t in rc.args.get("topic_ids") or [])  # type: ignore[union-attr]
        d = date.fromisoformat(str(rc.args["date"]))
        if dry.status == "CONFLICT":
            o.results.append(dry)
            o.audit_outcome = "REJECTED"
            if "ONE_TEST_PER_DAY" in dry.reason_codes:
                self._reason(o, "ONE_TEST_PER_DAY", f"You already have a test booked on {fmt_day(d)}. Want a different "
                             "day?", next_step="ASSESS.schedule", day=fmt_day(d))
            else:
                alt = dry.options[0]["start"] if dry.options else None
                self._reason(o, "NO_FREE_SLOT", f"There's no free slot on {fmt_day(d)}." + (
                    f" The next one is {fmt_day(parse_dt(alt).date())} at {parse_dt(alt):%H:%M}. Book that instead?"
                    if alt else " Want to pick another day?"), next_step="ASSESS.schedule", day=fmt_day(d))
            return

        def done(res: EngineResult) -> list[str]:
            st = parse_dt(res.data["start"])
            lines = [f"Booked: {topics} test, {fmt_day(st.date())} at {st:%H:%M}, {res.data['minutes']} minutes. "
                     f"You can undo it from the card."]
            if res.data.get("mode") == "TEST_OUT":
                lines.append("It's a test-out, so it may feel hard.")
            o.slots.update(topic=topics, date=fmt_day(st.date()), minutes=str(res.data["minutes"]))
            return lines

        self._apply_or_card(rc, pol, o, dry, f"Book a {topics} test on {fmt_day(d)}?", done,
                            f"Book a {topics} test on {fmt_day(d)}?")
        if o.audit_outcome == "APPLIED":
            res = o.results[-1]
            self._schedule_session_intent(rc, res)

    def _schedule_session_intent(self, rc: ResolvedCommand, res: EngineResult) -> None:
        """Flow B step 6: a SCHEDULED_INTENT that builds the session and reminds the evening before."""
        sid = rc.student_id
        start = parse_dt(res.data["start"])
        fire = datetime.combine(start.date() - timedelta(days=1), datetime.strptime("18:00", "%H:%M").time(),
                                start.tzinfo)
        if fire <= self.now():
            fire = self.now() + timedelta(minutes=1)
        e = PersonaEntry(student_id=sid, kind="SCHEDULED_INTENT",
                         subject_refs=[f"topic:{t}" for t in rc.args.get("topic_ids") or []],  # type: ignore
                         value={"command": "ASSESS.schedule", "slots": {
                             "topic_ids": rc.args.get("topic_ids"), "date": start.date().isoformat(),
                             "max_minutes": res.data["minutes"], "mode": res.data.get("mode"),
                             "event_id": res.data.get("event_id"), "start": start.isoformat()}},
                         text=f"Test on {', '.join(self.engines.kb.topic_label(t) for t in rc.args.get('topic_ids') or [])}"
                              f" on {fmt_day(start.date())}",
                         modality="COMMITTED",
                         provenance=Provenance(source="USER_UTTERANCE",
                                               turn_id=rc.quote.turn_id if rc.quote else rc.turn_id, zone="Z1",
                                               quote=rc.quote.text if rc.quote else None,
                                               quote_verified=bool(rc.quote)),
                         confidence=0.9, trigger={"type": "DATE", "at": fire.isoformat()},
                         on_fire="BUILD_SESSION_AND_REMIND",
                         execution="AUTO" if rc.source == "STUDENT" else "CONFIRM",
                         fallback="NEXT_FREE_SLOT_WITHIN_48H", valid_from=self.now().isoformat())
        e.idempotency_key = f"{e.entry_id}#1"
        if rc.source == "STUDENT":
            # the reminder of a test the student booked themselves follows from their own applied command (as the
            # cadence reminder does): no debate, which once asked "at what time?" and left it unfired, unprepared
            e.status = "ACTIVE"
            e.countersign = {"rule": "STUDENT_COMMAND", "command": "ASSESS.schedule"}
            self.persona.kernel_upsert(self._kernel_token(sid), e)
            return
        patch = MemoryPatch(student_id=sid, session_id=rc.session_id, turn_id=rc.turn_id, op="CREATE", entry=e,
                            basis=[f"turn:{rc.turn_id}#q0"])
        self.submit(patch, self._agent_token())

    def _tests(self, sid: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return [e for e in self.engines.calendar_events(sid, start, end, ["ASSESSMENT"])
                if e.get("status") not in ("CANCELLED", "MISSED")]

    def _recent_test(self, sid: str, days: int) -> Optional[str]:
        """A test taken or booked within ``days`` either side of now (so a reminder would be noise): a booked test
        on the calendar, or a test the student took from the practice screen (an assessment-engine session)."""
        now = self.now()
        hits = self._tests(sid, now - timedelta(days=days), now + timedelta(days=days)) if days else []
        if hits:
            return hits[0]["event_id"]
        if days and self.engines.has_tool("assessment.get_student"):
            aid = self.state.load(sid).get("assessment_student_id") or sid
            try:
                sessions = self.engines.tool("assessment.get_student", {"student_id": aid}).get("sessions") or []
            except EngineError:
                return None
            for s in sessions:
                at = s.get("finished_at") or s.get("created_at")
                if at and now - timedelta(days=days) <= parse_dt(at) <= now + timedelta(days=days):
                    return s.get("session_id")
        return None

    @_clocked
    def _sync_cadence_reminder(self, sid: str) -> Optional[str]:
        """Exactly one cadence reminder while a cadence is set: N days after the latest test (or from now), at
        18:00; never auto-booking. Changing, undoing or clearing the cadence replaces or removes it."""
        tok = self._kernel_token(sid)
        for e in self.persona.live(sid, ["SCHEDULED_INTENT"]):
            if e.value.get("kind") == "CADENCE_REMINDER" and e.status == "ACTIVE":
                self.persona.set_status(tok, sid, e.entry_id, "EXPIRED")
        st = self.state.load(sid)["assessment_settings"]
        n = st.get("cadence_days")
        if not n:
            return None
        n, now = int(n), self.now()
        past = self._tests(sid, now - timedelta(days=60), now)
        base = max((parse_dt(e["start"]) for e in past), default=now)
        fire = datetime.combine((base + timedelta(days=n)).date(), datetime.strptime("18:00", "%H:%M").time(),
                                now.tzinfo)
        if fire <= now:
            fire = datetime.combine((now + timedelta(days=n)).date(), datetime.strptime("18:00", "%H:%M").time(),
                                    now.tzinfo)
        every = "every day" if n == 1 else "every week" if n == 7 else f"every {n} days"
        e = PersonaEntry(student_id=sid, kind="SCHEDULED_INTENT", subject_refs=[],
                         value={"command": "NOTIFY", "kind": "CADENCE_REMINDER", "cadence_days": n,
                                "message": f"It's been {n} day{'s' if n != 1 else ''} since your last test. Want me "
                                           f"to book one?"},
                         text=f"Remind to take a test {every}", modality="COMMITTED",
                         provenance=Provenance(source="STUDENT_CONFIRM", quote=st.get("cadence_text"),
                                               quote_verified=bool(st.get("cadence_text"))),
                         confidence=1.0, status="ACTIVE", trigger={"type": "DATE", "at": fire.isoformat()},
                         on_fire="REMIND", execution="NOTIFY_ONLY", valid_from=now.isoformat(),
                         countersign={"rule": "STUDENT_COMMAND", "command": "ASSESS.set_cadence"})
        e.idempotency_key = f"{e.entry_id}#1"
        self.persona.kernel_upsert(tok, e)
        return e.entry_id


    def _x_pref_update(self, rc: ResolvedCommand, pol: PolicyDecision, o: Outcome, g: Optional[GuardedTurn]) -> None:
        if rc.args.get("field") == "move_once":
            self._move_once(rc, pol, o)
            return
        if rc.args.get("field") == "hours_this_week":
            self._hours_this_week(rc, pol, o)
            return
        f, v = str(rc.args["field"]), rc.args["value"]
        days_txt = ", ".join(("Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays")[int(d)]
                             for d in (v if isinstance(v, list) else [v])) if f == "no_study_days" else ""
        shown = {"no_study_days": days_txt,
                 "hours_per_week": f"{_hours(float(v))} hours a week" if isinstance(v, (int, float)) else str(v),
                 "max_item_minutes": f"{v} minutes", "preferred_windows": ", ".join(_window_label(x) for x in v) if isinstance(v, list) else v,
                 "formats": ", ".join(x.lower() for x in v) if isinstance(v, list) else v,
                 "affect_tracking": "on" if v else "off",
                 "excluded_subjects": ", ".join(v) if isinstance(v, list) else str(v),
                 "goal_hours": "; ".join(f"{_hours(float(h))} h for " + " and ".join(
                     self.engines.kb.goals[r].name if r in self.engines.kb.goals else r for r in k.split("+"))
                     for k, h in v.items()) if isinstance(v, dict) else str(v)}.get(f, str(v))
        dry = self._engine(rc, "DRY_RUN")
        extra = [] if f == "affect_tracking" else ["This week's plan has been adjusted."]
        if f == "avoid_windows":
            shown = ", ".join(_window_label(x) for x in (v if isinstance(v, list) else [v]))
        ask = f"Keep {days_txt} free of study?" if f == "no_study_days" else \
            f"Keep {shown} free of study?" if f == "avoid_windows" else f"Change {FIELD_LABEL.get(f, f)} to {shown}?"
        self._apply_or_card(rc, pol, o, dry, ask,
                            lambda r: [f"Done: no study on {days_txt} from now on." if f == "no_study_days" else
                                       f"Done: {FIELD_LABEL.get(f, f)} is now {shown}."] + extra, ask)
        o.slots.update(field_label=FIELD_LABEL.get(f, f), value=str(shown))

    def _hours_this_week(self, rc: ResolvedCommand, pol: PolicyDecision, o: Outcome) -> None:
        """"Go easy on me this week": fewer goal hours until Sunday, the standing setting untouched. A not-busy,
        all-day calendar event scales that week's goal study (the factor exam weeks carry); classes and course work
        stay, and the week after is back to normal with nothing to undo."""
        usual = float(getattr(self.engines.student(rc.student_id).preferences, "hours_per_week", 0) or 0)
        want = float(rc.args["value"])
        if usual <= 0 or want >= usual:
            o.mode = "QUERY"
            o.lines.append(f"You're set to {_hours(usual)} hours a week, so {_hours(want)} this week wouldn't make "
                           "it any lighter.")
            return
        now = self.clock()
        start = datetime.combine(now.date(), time(0, 0), tzinfo=now.tzinfo)
        end = datetime.combine(now.date() + timedelta(days=6 - now.weekday()), time(23, 59, 59), tzinfo=now.tzinfo)
        ev = rc.model_copy(update={"command": "CAL.add_event", "args": {
            "title": f"Lighter week: {_hours(want)} h of goal study", "start": start.isoformat(),
            "end": end.isoformat(), "event_type": "MISC", "light_week": True, "factor": round(want / usual, 3)}})
        ask = f"Cut your goal study to {_hours(want)} hours this week (usually {_hours(usual)})?"
        self._apply_or_card(ev, pol, o, self._engine(ev, "DRY_RUN"), ask, lambda r: [
            f"Done: {_hours(want)} hours of goal study this week instead of {_hours(usual)}. Classes and course work "
            "stay as they are, and next week is back to normal."], ask)
        o.slots.update(field_label="this week's goal study", value=f"{_hours(want)} hours")

    def _move_once(self, rc: ResolvedCommand, pol: PolicyDecision, o: Outcome) -> None:
        """One day's study blocks into the asked window; the standing study window is not touched (RC1)."""
        day = date.fromisoformat(str(rc.args["day"]))
        dry = self._engine(rc, "DRY_RUN")
        moves = dry.data.get("moves") or []
        when = "tomorrow" if day == self.now().date() + timedelta(days=1) else fmt_day(day)
        if dry.status != "OK" or not moves:
            o.mode = "QUERY"
            o.lines.append(f"You have no study block {when} to move." if "NOTHING_TO_MOVE" in dry.reason_codes else
                           f"There's no free time in {rc.args['window']} {when} for your study blocks, so I left "
                           "them where they are.")
            return
        desc = "; ".join(f"{m['title']} to {m['new_start'][11:16]}" for m in moves[:3])
        ask = f"Move {when}'s study to {rc.args['window']} ({desc})?"
        self._apply_or_card(rc, pol, o, dry, ask, lambda r: [
            f"Done: moved {when}'s study ({desc}). Your usual study times stay as they are."] + (
            [f"{len(r.data.get('unplaced') or [])} block(s) didn't fit in that window and stay where they were."]
            if r.data.get("unplaced") else []), ask)
        o.slots.update(field_label="tomorrow's study" if when == "tomorrow" else f"study on {when}",
                       value=rc.args["window"])


    # -------------------------------------------------- T4 changes (always a card with the diff)
    def _x_plan_pin_course(self, rc: ResolvedCommand, pol: PolicyDecision, o: Outcome, g: Optional[GuardedTurn]) -> None:
        self._pin_preview(rc, o, lead="")


    # ================================================== proposals from the Personalization Agent (6)
    @_clocked
    def submit(self, p: Any, token: CapabilityToken, fact_id: Optional[str] = None,
               replaces: Optional[list[str]] = None) -> dict[str, Any]:
        sid = p.student_id
        kind = type(p).__name__
        try:
            self.caps.check(token, f"emit:{kind}", sid)
        except CapabilityError as e:
            self._audit(sid, getattr(p, "turn_id", None), "PERSONALIZATION", token_id=token.token_id, outcome="REJECTED",
                        gates=[{"gate": "capability", "pass": False, "detail": str(e)}])
            return {"outcome": "REJECT", "reason": str(e)}
        if isinstance(p, FollowUpRequest):
            q = self.budget.enqueue(p)
            return {"outcome": "QUEUED", "question_id": q.question_id}
        if isinstance(p, MemoryPatch):
            return self._submit_patch(p, token, fact_id, replaces or [])
        return {"outcome": "REJECT", "reason": "unknown proposal type"}

    # ================================================== onboarding handoff (Assess -> Personalize, D39)
    def _write_onboarding_entries(self, sid: str, entries: list[Any], key: str, retire_missing: bool,
                                  provisional: bool = False) -> tuple[list[str], list[str], list[str]]:
        """Write onboarding's entries, one live entry per ``onboarding_key``: unchanged ones stay, changed ones get
        a new version. ``retire_missing`` (the final hand-off): keys no longer in the report are retired.
        ``provisional`` (live writes during onboarding): the value carries ``provisional: true`` until the hand-off
        writes the confirmed version over it."""
        tok = self._kernel_token(sid)
        live = {e.value.get("onboarding_key"): e for e in self.persona.all(sid, include_retired=False)
                if e.provenance.source == "ONBOARDING" and e.status == "ACTIVE"}
        written, unchanged, retired = [], [], []
        for e in entries:
            if provisional:
                e.value = {**e.value, "provisional": True}
            k = e.value["onboarding_key"]
            old = live.pop(k, None)
            if old is not None and old.text == e.text and old.value == e.value:
                unchanged.append(old.entry_id)
                continue
            if old is not None:
                new = self.persona.new_version(tok, old, {
                    "text": e.text, "value": e.value, "kind": e.kind, "modality": e.modality,
                    "subject_refs": e.subject_refs, "provenance": e.provenance, "countersign": e.countersign,
                    "confidence": e.confidence, "status": "ACTIVE"})
                written.append(new.entry_id)
            else:
                e.idempotency_key = f"{key}:{k}"
                self.persona.kernel_upsert(tok, e)
                written.append(e.entry_id)
        if retire_missing:
            for k, old in live.items():  # in an older report, not in this one (a missing input was given since)
                self.persona.set_status(tok, sid, old.entry_id, "FULFILLED" if old.kind == "OPEN_QUESTION" else
                                        "SUPERSEDED", countersign={"rule": "ONBOARDING_NEWER_REPORT", "key": key})
                retired.append(old.entry_id)
        return written, unchanged, retired

    @_clocked
    def onboarding_progress(self, report: dict[str, Any], cfg: Optional[dict[str, Any]] = None
                            ) -> list[dict[str, Any]]:
        """Live memory during onboarding (D45): after each answer, the entries the partial report supports are
        written provisional, so the student sees "Updated memory ...". Memory only: no plan, no study blocks, no
        follow-up cards, nothing retired. The hand-off (``ingest_onboarding``) confirms them."""
        if cfg is None:
            from onboarding.config import thresholds
            cfg = thresholds()["handoff"]
        sid = report["student_id"]
        prop = self.agent.from_onboarding(report, cfg)
        # what the student said, not the report's own summary (written once, at the hand-off)
        said = [e for e in prop["entries"] if e.value.get("onboarding_key") not in LIVE_SKIP_KEYS]
        written, _, _ = self._write_onboarding_entries(sid, said, f"onboarding-live:{report['assessment_id']}",
                                                       retire_missing=False, provisional=True)
        by_id = {e.entry_id: e for e in self.persona.all(sid, include_retired=False)}
        return [{"entry_id": i, "key": by_id[i].value.get("onboarding_key"), "text": by_id[i].text}
                for i in written if i in by_id]

    @_clocked
    def ingest_onboarding(self, report: dict[str, Any], cfg: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Take a committed assess.v1 report from onboarding.

        The Personalization Agent proposes (``from_onboarding``); the kernel writes. Entries the student confirmed on
        onboarding's review screen are written ACTIVE with provenance ONBOARDING (no debate: there is no chat quote
        to gate, and the student already confirmed them). Follow-up cards are queued only where an answer runs a
        command. The first plan is built here, so it is ready at first login. Idempotent per report version; a newer
        version supersedes the entries whose content changed and retires the ones it no longer contains."""
        if cfg is None:
            from onboarding.config import thresholds
            cfg = thresholds()["handoff"]
        sid = report["student_id"]
        key = f"onboarding:{report['assessment_id']}#v{int(report.get('assessment_version') or 1)}"
        st = self.state.load(sid)
        if key in st["processed_keys"]:
            return {**(st["onboarding_handoffs"].get(key) or {}), "status": "already_handed_off"}
        prop = self.agent.from_onboarding(report, cfg)
        written, unchanged, retired = self._write_onboarding_entries(sid, prop["entries"] + prop["open"], key,
                                                                     retire_missing=True)
        questions = [self.budget.enqueue(q).question_id for q in prop["followups"]]
        plan_built, plan_version, plan_error = False, None, None
        if cfg.get("build_plan", True):
            try:
                plan = self.engines.ensure_plan(sid)
                plan_built = plan is not None
                plan_version = (plan or {}).get("version")
                if not plan_built:  # say why (the adapter records it), instead of plan_error None (F2)
                    plan_error = getattr(self.engines, "last_plan_error", None) or "no plan was built"
            except Exception as ex:  # noqa: BLE001  memory and cards stand; the plan builds on the first chat instead
                plan_error = f"{type(ex).__name__}: {ex}"[:300]
        result = {"status": "handed_off", "key": key, "entries_written": written, "entries_unchanged": unchanged,
                  "entries_retired": retired, "followups": questions, "plan_built": plan_built,
                  "plan_version": plan_version, "plan_error": plan_error}
        rec = self._audit(sid, None, "PERSONALIZATION", outcome="APPLIED", decision_rule="ONBOARDING_HANDOFF",
                          detail={**result, "assessment_id": report["assessment_id"]})
        result["audit_id"] = rec.audit_id
        self.bus.publish(ChangeEvent(student_id=sid, session_id="onboarding", event_type="memory.changed",
                                     payload={"source": "onboarding", "key": key, "entries": written,
                                              "retired": retired}))

        def mark(d: dict[str, Any]) -> None:
            d["processed_keys"].append(key)
            d["onboarding_handoffs"][key] = result
        self.state.update(sid, mark)
        return result

    # onboarding.event topic -> bus event type (D40); onboarding's topics are a subset of the bus's types
    ONBOARDING_TOPICS = ("profile.changed", "goal.changed", "preferences.changed", "evidence.recorded",
                         "onboarding.completed")

    @_clocked
    def receive_onboarding_event(self, row: dict[str, Any]) -> dict[str, Any]:
        """The bus consumer for onboarding.event: one row -> one ChangeEvent on this bus, so its subscribers react
        as they do to the kernel's own events (evidence.recorded ticks the student's scheduler, ...). Exactly once
        per event id here, even when onboarding redelivers a row whose delivered mark failed to commit. An unknown
        topic raises, so the row stays undelivered with the reason instead of being dropped."""
        sid, eid = row["student_id"], row["event_id"]
        if row["topic"] not in self.ONBOARDING_TOPICS:
            raise ValueError(f"unknown onboarding event topic {row['topic']!r}")
        key = f"onboarding_event:{eid}"
        if key in self.state.load(sid)["processed_keys"]:
            return {"status": "duplicate", "event_id": eid}
        ev = ChangeEvent(student_id=sid, session_id=row.get("session_id") or "onboarding",
                         event_type=row["topic"],  # type: ignore[arg-type]
                         payload={**(row.get("payload") or {}), "source": "onboarding", "onboarding_event_id": eid})
        self.state.update(sid, lambda d: d["processed_keys"].append(key))
        self.bus.publish(ev)
        return {"status": "published", "event_id": eid, "msg_id": ev.msg_id}

    def _submit_patch(self, p: MemoryPatch, token: CapabilityToken, fact_id: Optional[str],
                      replaces: list[str]) -> dict[str, Any]:
        """A memory entry from the personalization agent. mem0 reconcile already decided what it replaces
        (``replaces``: the entries of the facts it superseded); the kernel only runs the code checks and applies it.
        Checks: the store's own (capability, verbatim quote from that student turn, write rate, not an instruction),
        then every ref exists and no HARD rule is broken (``_hard_check``)."""
        sid, e = p.student_id, p.entry
        ktok = self._kernel_token(sid)
        quote = QuoteSpan(turn_id=e.provenance.turn_id or "", zone="Z1", start=0, end=len(e.provenance.quote or ""),
                          text=e.provenance.quote or "") if e.provenance.quote else None

        def rejected(rule: str, reason: str) -> dict[str, Any]:
            rec = self._audit(sid, p.turn_id, "PERSONALIZATION", token_id=token.token_id, outcome="REJECTED",
                              quote=quote, decision_rule=rule, gates=[{"gate": rule, "pass": False, "detail": reason}],
                              detail={"entries": [e.entry_id]})
            return {"entry_id": e.entry_id, "outcome": "REJECT", "rule": rule, "reason": reason,
                    "audit_id": rec.audit_id}

        try:
            written = self.persona.agent_write(token, e, p.session_id)
        except (PersonaWriteError, CapabilityError) as ex:
            return rejected(getattr(ex, "code", "capability"), str(ex))
        bad = [r for r in e.subject_refs if not self._ref_exists(r)]
        hard = f"unknown refs {bad}" if bad else self._hard_check(p)
        if hard:
            self.persona.set_status(ktok, sid, e.entry_id, "REJECTED", countersign={"rule": "CHECK", "reason": hard})
            return rejected("CHECK", hard)
        if fact_id:
            self.semantic.link_entry(sid, fact_id, written.entry_id)
        cal = self._calendar_applied_in_turn(sid, p.turn_id) if e.kind == "CONSTRAINT" else None
        # "My sister's wedding is Dec 10-14, so I can't study those days": the same turn already put it on the
        # calendar, so the constraint is kept as an actioned memory
        self.persona.set_status(ktok, sid, e.entry_id, "ACTIVE", countersign={"rule": "STUDENT_SAID"},
                                **({"promoted_to": {"kind": "CALENDAR_EVENT", "audit_id": cal}} if cal else {}))
        for old in replaces:
            o_e = self.persona.get(sid, old)
            if o_e is None or o_e.status != "ACTIVE" or old == e.entry_id:
                continue
            self.persona.set_status(ktok, sid, old, "SUPERSEDED")
            self.semantic.invalidate_for_entry(ktok, sid, [old], "SUPERSEDED")  # keep both memories in step
            self._notice(sid, f"I've updated what I remember: \"{e.text}\" replaces \"{o_e.text}\".")
        self._after_accept(sid, p, e)
        rec = self._audit(sid, p.turn_id, "PERSONALIZATION", token_id=token.token_id, quote=quote,
                          tier="T1" if e.kind == "FACT" else "T2", decision_rule="STUDENT_SAID", outcome="APPLIED",
                          detail={"entries": [e.entry_id], "replaces": replaces})
        return {"entry_id": e.entry_id, "outcome": "ACCEPT", "rule": "STUDENT_SAID", "audit_id": rec.audit_id}

    # -------------------------------------------------- study reminders the student asks for


    def _schedule_reminder(self, sid: str, task: str, fire: datetime, repeat_days: int, quote: Optional[str],
                           turn_id: Optional[str]) -> str:
        tok = self._kernel_token(sid)
        e = PersonaEntry(student_id=sid, kind="SCHEDULED_INTENT", subject_refs=[],
                         value={"command": "NOTIFY", "kind": "STUDY_REMINDER", "task": task,
                                "repeat_days": repeat_days, "message": f"Reminder: time to {task}."},
                         text=f"Remind to {task}" + (" weekly" if repeat_days == 7 else " daily" if repeat_days == 1
                                                     else ""),
                         modality="COMMITTED",
                         provenance=Provenance(source="USER_UTTERANCE", turn_id=turn_id, zone="Z1", quote=quote,
                                               quote_verified=bool(quote)),
                         confidence=1.0, status="ACTIVE", trigger={"type": "DATE", "at": fire.isoformat()},
                         on_fire="REMIND", execution="NOTIFY_ONLY", valid_from=self.now().isoformat(),
                         countersign={"rule": "STUDENT_COMMAND", "command": "REMINDER"})
        e.idempotency_key = f"{e.entry_id}#1"
        self.persona.kernel_upsert(tok, e)
        return e.entry_id

    def _calendar_applied_in_turn(self, sid: str, turn_id: Optional[str]) -> Optional[str]:
        if not turn_id:
            return None
        for o in getattr(self._local, "turn_outcomes", None) or []:  # this turn, before its audit rows exist
            if o.command == "CAL.add_event" and o.audit_outcome == "APPLIED":
                return f"turn:{turn_id}"
        for r in reversed(self.audit.rows(sid, limit=20)):
            if r.turn_id == turn_id and r.command == "CAL.add_event" and r.outcome == "APPLIED":
                return r.audit_id
        return None

    def _after_accept(self, sid: str, p: MemoryPatch, e: PersonaEntry) -> None:
        """Flow A step 6: an accepted course intent gets a registration reminder (EVENT trigger). Settings are not
        changed from memory: when the student states a study time or a day off, the agent calls PREF.update in the
        same turn, with its own dry run and card."""
        if e.kind == "INTENT" and e.value.get("action") == "TAKE_COURSE" and e.value.get("term") and \
                e.modality in ("COMMITTED", "PLANNED"):
            opens = registration_dates(str(e.value["term"]))["pre_registration_opens"]
            at = datetime.combine(opens - timedelta(days=3), datetime.strptime("10:00", "%H:%M").time(),
                                  self.now().tzinfo)
            if at <= self.now():
                return
            si = PersonaEntry(student_id=sid, kind="SCHEDULED_INTENT", subject_refs=e.subject_refs,
                              value={"command": "NOTIFY", "message": f"Pre-registration for {e.value['term']} opens in "
                                                                     f"3 days. Remember to register for "
                                                                     f"{e.value['course_code']}."},
                              text=f"Remind about registering for {e.value['course_code']}",
                              modality=e.modality, provenance=e.provenance, confidence=e.confidence,
                              trigger={"type": "EVENT", "event_kind": f"ACADEMIC:pre_registration:{e.value['term']}",
                                       "lead_days": 3, "at": at.isoformat()},
                              on_fire="REMIND", execution="NOTIFY_ONLY", derived_from=[e.entry_id],
                              valid_from=self.now().isoformat())
            si.idempotency_key = f"{si.entry_id}#1"
            self.submit(MemoryPatch(student_id=sid, session_id=p.session_id, turn_id=p.turn_id, op="CREATE",
                                    entry=si, basis=p.basis), self._agent_token())

    CLARIFY_TTL_H = 6  # an unanswered clarifying question stops capturing messages after this many hours

    def _notice(self, sid: str, text: str, until: Optional[datetime] = None) -> None:
        """``until``: the notice is about something that happens then, and is not said after it (B6)."""
        def f(d: dict[str, Any]) -> None:
            d.setdefault("notifications", []).append(text)
            if until is not None:
                d.setdefault("notification_until", {})[text] = until.isoformat()
        self.state.update(sid, f)


    # ================================================== the reply (step 8): written by the personalization agent


    # ================================================== scheduler (7.3)
    @_clocked
    def handle_intent_due(self, ev: IntentDue) -> dict[str, Any]:
        sid = ev.student_id
        with self.files.lock(sid):
            self._local.sid = sid
            st = self.state.load(sid)
            if ev.idempotency_key in st["processed_keys"]:
                return {"status": "DUPLICATE"}
            self.state.update(sid, lambda d: d["processed_keys"].append(ev.idempotency_key))
            e = self.persona.get(sid, ev.entry_id)
            tok = self._kernel_token(sid)
            self._publish(sid, "scheduler", None, "intent.due", {"entry_id": ev.entry_id})
            if e is None or e.status != "ACTIVE":
                return {"status": "SKIPPED", "reason": "entry not ACTIVE"}
            bad = [r for r in e.subject_refs if not self._ref_exists(r)]
            if bad:
                self.persona.set_status(tok, sid, e.entry_id, "EXPIRED")
                return {"status": "EXPIRED", "reason": f"unknown refs {bad}"}
            e.fire_count += 1
            self.persona.kernel_upsert(tok, e)
            v = e.value
            out: dict[str, Any] = {"status": "OK"}
            if v.get("kind") == "CADENCE_REMINDER":
                n = int(v.get("cadence_days") or 0)
                recent = self._recent_test(sid, n)
                if recent:  # a test taken or booked within the cadence: no nudge, the next one counts from it
                    out["skipped"] = f"test {recent}"
                else:
                    self._notice(sid, v.get("message") or e.text)
                    out["notified"] = True
                self.persona.set_status(tok, sid, e.entry_id, "FULFILLED")
                self._sync_cadence_reminder(sid)
            elif v.get("command") == "NOTIFY" or e.execution == "NOTIFY_ONLY":
                self._notice(sid, v.get("message") or e.text)
                self.persona.set_status(tok, sid, e.entry_id, "FULFILLED")
                out["notified"] = True
                if v.get("kind") == "STUDY_REMINDER" and int(v.get("repeat_days") or 0) > 0:
                    # a weekly / daily reminder schedules its next occurrence when it fires
                    nxt = parse_dt(e.trigger["at"]) + timedelta(days=int(v["repeat_days"]))
                    while nxt <= self.now():
                        nxt += timedelta(days=int(v["repeat_days"]))
                    out["next"] = self._schedule_reminder(sid, v.get("task") or "study", nxt,
                                                          int(v["repeat_days"]), e.provenance.quote,
                                                          e.provenance.turn_id)
            elif v.get("command") == "ASSESS.schedule" and e.on_fire == "BUILD_SESSION_AND_REMIND":
                out.update(self._fire_session(sid, e))
            else:
                rc = ResolvedCommand(student_id=sid, session_id="scheduler", command=v["command"],
                                     args=v.get("slots", {}), source="SCHEDULER",
                                     quote=QuoteSpan(turn_id=e.provenance.turn_id or "", zone="Z1", start=0,
                                                     end=len(e.provenance.quote or ""), text=e.provenance.quote or ""))
                o = self.execute(rc, None, execution=e.execution)
                out["outcome"] = o.audit_outcome
                if o.cards:
                    self.state.update(sid, lambda d: d.setdefault("agent_cards", []).extend(c.card_id for c in o.cards))
                self.persona.set_status(tok, sid, e.entry_id, "FULFILLED" if o.audit_outcome in (
                    "APPLIED", "CARD_SHOWN") else "EXPIRED")
            self._audit(sid, None, "SCHEDULER", command=v.get("command") if v.get("command") in COMMANDS else None,
                        outcome="APPLIED" if out.get("status") == "OK" else "REJECTED",
                        detail={"entry_id": e.entry_id, "key": ev.idempotency_key, **out})
            return out

    def _fire_session(self, sid: str, e: PersonaEntry) -> dict[str, Any]:
        """Build the session from the latest mastery, re-check the slot, remind; fallback once (7.3.4)."""
        tok = self._kernel_token(sid)
        s = e.value["slots"]
        topics = ", ".join(self.engines.kb.topic_label(t) for t in s.get("topic_ids") or [])
        ev_id = s.get("event_id")
        start = None
        day = date.fromisoformat(s["date"]) if s.get("date") else self.now().date()
        tz = self.now().tzinfo
        # look the test up around its own date (a late firing must not mistake "not near now" for "gone")
        evs = [x for x in self.engines.calendar_events(sid, datetime.combine(day - timedelta(days=1), time.min, tz),
                                                       datetime.combine(day + timedelta(days=2), time.min, tz),
                                                       ["ASSESSMENT"]) if x["event_id"] == ev_id]
        if evs and evs[0].get("status") == "CANCELLED":
            # cancelled on purpose (the student undid or cancelled it): do not book it again behind their back
            self.persona.set_status(tok, sid, e.entry_id, "EXPIRED")
            return {"expired": True, "reason": "event cancelled"}
        if evs and parse_dt(evs[0]["end"]) <= self.now():
            # the reminder fired late and the test time has passed: nothing to remind or re-book
            self.persona.set_status(tok, sid, e.entry_id, "EXPIRED")
            return {"expired": True, "reason": "test time already passed"}
        ok = bool(evs)
        if ok:
            start = parse_dt(evs[0]["start"])
            clash = [b for b in self.engines._busy(sid, start, parse_dt(evs[0]["end"]))
                     if b.get("lock") == "HARD" and b["event_id"] != ev_id]
            ok = not clash
        if ok and start:
            prep = self.engines.prepare_test(sid, ev_id, list(s.get("topic_ids") or []), s.get("mode"),
                                             int(s.get("max_minutes") or 30))
            line = f"Reminder: your {topics} test is on {fmt_day(start.date())} at {start:%H:%M}."
            if prep.get("job_id"):
                line += " I'm preparing its questions from your latest progress."
            self._notice(sid, line, until=start)
            self.persona.set_status(tok, sid, e.entry_id, "FULFILLED")
            return {"reminded": True, "prepared": prep}
        # fallback: next free slot within 48 hours, once
        base = date.fromisoformat(s["date"])
        for k in (0, 1, 2):
            rc = ResolvedCommand(student_id=sid, session_id="scheduler", command="ASSESS.schedule",
                                 args={"topic_ids": s.get("topic_ids"), "date": (base + timedelta(days=k)).isoformat(),
                                       "length_min": s.get("max_minutes")}, source="SCHEDULER")
            if (base + timedelta(days=k)) < self.now().date():
                continue
            dry = self._engine(rc, "DRY_RUN")
            if dry.status == "OK":
                res = self._engine(rc, "APPLY")
                if res.status == "OK":
                    st = parse_dt(res.data["start"])
                    self._notice(sid, f"Your {topics} test slot was taken, so I moved it to {fmt_day(st.date())} at "
                                      f"{st:%H:%M}.", until=st)
                    self.persona.set_status(tok, sid, e.entry_id, "FULFILLED")
                    return {"rebooked": res.data["event_id"]}
        self._notice(sid, f"I couldn't find a slot for your {topics} test in the next two days. Want to pick a new day?")
        self.persona.set_status(tok, sid, e.entry_id, "EXPIRED")
        return {"expired": True}

    # ================================================== daily jobs
    @_clocked
    def nightly(self, sid: str) -> dict[str, Any]:
        """Daily: missed blocks, the week roll, fulfilment and expiry of memory, learner profile, stale onboarding memory."""
        with self.files.lock(sid):
            self._local.sid = sid
            # mark the day's unfinished study blocks / tests MISSED first: the observers learn from MISSED/DONE,
            # and the plan rolls the missed work forward
            missed: list[str] = []
            if self.engines.has_tool("calendar.audit_missed"):
                try:
                    r = self.engines.tool("calendar.audit_missed", {"student_id": sid,
                                                                    "current_time": self.now().isoformat()})
                    missed = list(r.get("missed_event_ids") or [])
                except EngineError:
                    pass
            rolled = False
            if missed:
                self.engines.calendar_changed(sid)
            else:
                # nothing missed still needs a new week: the two-week plan only moves when something changes, so a
                # student who does every block would run out of scheduled study once its horizon passes. Once
                # today is in the plan's last horizon week (or past it), plan again from today.
                plan = self.engines.current_plan(sid) or {}
                weekly = plan.get("weekly_plan") or {}
                # the weeks in the calendar, not the whole schedule: the later weeks are an outline only
                horizon = weekly.get("calendar_weeks") or weekly.get("horizon_weeks") or []
                y, w, _ = self.now().isocalendar()
                if horizon and f"{y}-W{w:02d}" not in horizon[:-1]:
                    self.engines.calendar_changed(sid)
                    rolled = True
            out = {"fulfilment": self.agent.fulfilment_check(sid)}
            self.agent.learner_profile(sid)
            out["missed"] = missed
            out["rolled_week"] = rolled
            out["expired"] = self.expire_stale(sid)
            out["episode_retries"] = self.episode_writer.retry_overnight(sid)
            return out

    @_clocked
    def expire_stale(self, sid: str) -> list[str]:
        """Onboarding memory left provisional past the idle stretch is retired."""
        now = self.now()
        tok = self._kernel_token(sid)
        gone = []
        # memory written live during an onboarding the student never finished stays provisional; after a configured
        # idle stretch it is retired, so an abandoned answer does not steer the plan (O1)
        idle = now - timedelta(days=int(tunables.get("provisional_idle_days", 14)))
        for e in self.persona.all(sid, include_retired=False):
            if e.status == "ACTIVE" and e.provenance.source == "ONBOARDING" and (e.value or {}).get("provisional"):
                since = e.valid_from or getattr(e, "created_at", None)
                if since and parse_dt(str(since)) <= idle:
                    self.persona.set_status(tok, sid, e.entry_id, "EXPIRED",
                                            countersign={"rule": "PROVISIONAL_IDLE"})
                    gone.append(e.entry_id)
        return gone


    # ================================================== memory panel (4.11)
    def panel_action(self, req: TurnRequest) -> Reply:
        from orchestrator.api.panel import run_panel_action
        return run_panel_action(self, req)
