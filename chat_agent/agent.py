"""The chat agent loop (chat_agent_plan.md sections 3, 5 and 7).

One student turn: save the message, build the prompt (system rules + skill index, the state card, recent turns, the
student's text as DATA), then let the model answer, call tools, load skills or spawn subagents, up to a step limit.
Writes become cards (actions.py). Every message and tool call is saved in the chat log (store.py).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import timedelta
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any, Optional

from . import catalog, prompts, trace
from .progress import STEPS, Progress, tool_line
from .review import follow_ups as make_follow_ups, review
from .actions import Actions, ProposalRefused, card_json
from .clock import Clock, iso, system_clock
from .commands import Commands
from .config import Settings
from .gateway import INJECTED_ARGS, Gateway, inject, model_schema
from .guard import ChatGuard, Memory, Screened
from .mood import Mood  # MOOD
from .llm import Backend, Completion, ToolCall, fn_name, tool_name
from .skills import SkillLibrary
from .state_card import StateCards
from .store import ChatStore, new_id

log = logging.getLogger(__name__)

BUILTIN_TOOLS: dict[str, dict[str, Any]] = {
    "load_skill": {
        "description": "Read a skill's instructions by name (see the skill index). Not needed before using its "
                       "tools: they are all offered, and a skill's rules load by themselves on first use. Only for "
                       "reading a skill's rules before deciding what to do.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["name"],
                       "properties": {"name": {"type": "string"}}}},
    "spawn_agent": {
        "description": "Start a subagent (see the subagent index) with a fresh context. It cannot see this chat: put "
                       "everything it needs in task and inputs. Several spawn_agent calls in one response run at the "
                       "same time; their results come back together. background=true returns at once and the result "
                       "is shown at the student's next message.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["type", "task"],
                       "properties": {"type": {"type": "string"}, "task": {"type": "string"},
                                      "inputs": {"type": "object"}, "background": {"type": "boolean"}}}},
    "recall_memory": {
        "description": "What the student has told you about themselves in earlier chats (their memory: plans, "
                       "clubs, preferences, constraints), best matches first, each with the student's own quote and "
                       "the date it holds from. Use it before asking the student something they may have said.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["query"],
                       "properties": {"query": {"type": "string"}}}},
    "agent_status": {
        "description": "Status and result of a subagent started earlier (only when the student asks whether it is "
                       "ready; never to wait for it).",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["agent_id"],
                       "properties": {"agent_id": {"type": "string"}}}},
}
SUBAGENT_RESULT_KEYS = ("summary", "result", "proposals", "ids_used")
NO_MODEL = "The chat model is not set up (CHAT_LLM_MODEL is a placeholder). Set it, restart, and try again."
KNOWLEDGE = "knowledge.answer"   # read-only, always available to the main agent (D134)
# text-to-SQL (orchestrator/retrieval/text_sql.py): the model reads the schema and writes its own SELECT
FOLLOW_UP_WAIT_S = 4.0  # the chips of an unchecked turn: the reply never waits longer than this for them
KNOWLEDGE_SQL = ("knowledge.schema", "knowledge.search", "knowledge.sql")
# what the grounding check looks for in a reply: course codes and engine ids (skills, goals, non-course skills)
GROUNDED_TOKENS = re.compile(r"\b[A-Z]{2,4}\d{3}[A-Z]{0,2}\b|\b(?:sk|g|nc|gp)_[a-z0-9_]{2,}\b|\bS\d{3}\b")


_MD_BOLD = re.compile(r"(\*\*|__)(.+?)\1", re.S)
_MD_CODE = re.compile(r"`([^`\n]+)`")
_MD_HEAD = re.compile(r"^\s{0,3}#{1,6}\s+", re.M)
_MD_STAR_BULLET = re.compile(r"^(\s*)[*\u2022]\s+", re.M)


def plain_text(reply: str) -> str:
    """The web chat shows text as typed (no markdown renderer), so **bold**, `code` and # headings would show their
    marks. Keep the words, drop the marks; "- " bullets and line breaks stay."""
    out = _MD_BOLD.sub(r"\2", reply or "")
    out = _MD_CODE.sub(r"\1", out)
    out = _MD_HEAD.sub("", out)
    return _MD_STAR_BULLET.sub(r"\1- ", out)


@dataclass
class Turn:
    """What one run of the loop produced."""
    text: str = ""
    cards: list[dict[str, Any]] = field(default_factory=list)
    citations: list[dict[str, str]] = field(default_factory=list)
    client_actions: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Ctx:
    sid: str
    session_id: str
    turn_id: Optional[str]
    agent_id: Optional[str] = None          # None = the main agent
    subagent_type: Optional[str] = None
    allowed: Optional[set[str]] = None      # a subagent's fixed tool list
    text: str = ""                          # the student's message this turn (knowledge.answer's turn_text)
    knowledge: Optional[dict[str, Any]] = None  # this turn's latest knowledge.answer result (D135)
    ui_context: dict[str, Any] = field(default_factory=dict)
    cards: list[dict[str, Any]] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(default_factory=list)   # this turn's tool calls, for the reply check
    new_skills: list[Any] = field(default_factory=list)          # skills loaded by code this step (_auto_load)
    canned: bool = False                                        # the reply is a fixed message, not the model's
    client_actions: list[dict[str, Any]] = field(default_factory=list)


class ChatAgent:
    def __init__(self, settings: Settings, store: ChatStore, gateway: Gateway, main: Backend, sub: Backend,
                 skills: Optional[SkillLibrary] = None, clock: Clock = system_clock,
                 guard: Optional[ChatGuard] = None, memory: Optional[Memory] = None, simple: Optional[Backend] = None,
                 reviewer: Optional[Backend] = None):
        self.s, self.store, self.gw = settings, store, gateway
        self.simple = simple  # the model for simple turns (CHAT_SIMPLE_MODEL); none = the subagent model
        self.guard, self.memory = guard, memory
        self.main, self.sub = main, sub
        # the reply check and the follow-up chips (CHAT_REVIEW_MODEL, minimal reasoning); none = the subagent model
        self.reviewer = reviewer if reviewer is not None and not reviewer.offline else None
        self.skills = skills or SkillLibrary()
        self.agents = prompts.load_subagents()
        self.clock = clock
        self.cards = StateCards(gateway, store, clock, settings.prefetch)
        self.progress = Progress()
        self.commands = Commands(self)
        self.actions = Actions(store, gateway, clock, settings.card_ttl_days, on_applied=self.cards.invalidate)
        trace.configure(store.conninfo)
        self.pool = trace.Pool(max_workers=8, thread_name_prefix="chat-agent")
        self.background = trace.Pool(max_workers=4, thread_name_prefix="chat-subagent")
        self._known_ids: Optional[set[str]] = None
        self._names: dict[str, str] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._skill_lock = threading.Lock()
        self.mood = Mood.create(store.conninfo, clock, settings.orch_url, settings.orch_key)  # MOOD

    def _student_lock(self, sid: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(sid, threading.Lock())

    # ================================================================== website endpoints
    def handle_turn(self, sid: str, session_id: str, text: str, pasted: Optional[list[Any]] = None,
                    ui_context: Optional[dict[str, Any]] = None, msg_id: Optional[str] = None) -> dict[str, Any]:
        with self._student_lock(sid):
            now = self.clock()
            _, created = self.store.ensure_session(sid, session_id, now)
            if created:  # off the reply path: a summary is a model call
                self.background.submit(self._summarize_old_sessions, sid, session_id)
            turn_id = msg_id or new_id("t")
            self.progress.start(sid, turn_id)
            trace.bind(sid, session_id, turn_id)
            trace.event("turn", "start", {"student": sid, "session": session_id})
            if (name := self.commands.match(text)) is not None:  # a slash command: code runs it, no guard, no model
                self.store.add_message(sid, session_id, "student", text, now=now, turn_id=turn_id)
                reply, cards = self.commands.run(name, sid, session_id, turn_id, text)
                return self._reply(sid, session_id, turn_id, Turn(text=reply, cards=cards))
            screened = None
            if self.guard:  # the guard is told what the student may be answering
                self.progress.say(sid, "guard", STEPS["guard"])
                said = self.store.session_messages(sid, session_id, roles=("assistant",))
                screened = self.guard.screen(sid, session_id, text, pasted or [], said[-1]["text"] if said else "",
                                             self.mood.guard_values(sid) if self.mood else None)  # MOOD
            if screened:  # only the redacted words are kept or sent to a model
                text, pasted = screened.text, screened.pasted
                trace.event("guard", "rules", {"redacted_notes": screened.notes, "stop": screened.stop})
            self.store.add_message(sid, session_id, "student", text, now=now, turn_id=turn_id)
            notes = self._deliver_background(sid)
            self.background.submit(self._prepare_recurring_quiz, sid)
            if screened and screened.stop:
                out = Turn(text=screened.stop)
            elif self.main.offline:
                out = Turn(text=NO_MODEL)
            else:
                ctx = Ctx(sid=sid, session_id=session_id, turn_id=turn_id, ui_context=dict(ui_context or {}))
                out = self._main_turn(ctx, text, pasted or [], ui_context or {},
                                      notes + (screened.notes if screened else []), screened)
            if self.memory and text.strip():
                self.memory.learn(sid, session_id, turn_id, text)
            if self.mood:  # MOOD
                out = self.mood.after_turn(sid, session_id, turn_id, screened, out)
            return self._reply(sid, session_id, turn_id, out)

    def respond_card(self, sid: str, session_id: str, card_id: str, option: str) -> dict[str, Any]:
        if card_id.startswith("fu_"):  # a follow-up chip: its option id is the question, sent as the student's message
            return self.handle_turn(sid, session_id, option[:200])
        if self.mood and card_id.startswith(self.mood.PREFIX):  # MOOD
            return self.mood.respond(self, sid, session_id, card_id, option)
        with self._student_lock(sid):
            now = self.clock()
            self.store.ensure_session(sid, session_id, now)
            turn_id = new_id("t")
            self.progress.start(sid, turn_id)
            self.progress.say(sid, "card", STEPS["card"])
            # the website hides "[card ...]" lines from the transcript; the log keeps them
            self.store.add_message(sid, session_id, "student", f"[card {card_id}: {option}]", now=now, turn_id=turn_id)
            lines, rows = self.actions.respond(sid, session_id, card_id, option)
            return self._reply(sid, session_id, turn_id, Turn(text="\n".join(lines),
                                                               cards=[card_json(r) for r in rows]))

    def turns(self, sid: str, limit: int = 50, before: Optional[str] = None) -> dict[str, Any]:
        rows, more = self.store.turns(sid, limit, before)
        now = self.clock()

        def card(a: dict[str, Any]) -> dict[str, Any]:
            # as the live reply showed it, plus where it stands now; read only, so expiry is worked out, not stored
            expired = a["status"] == "proposed" and a["expires_at"] <= now
            return {**self._shown_card(card_json(a)), "status": "expired" if expired else a["status"]}

        return {"turns": [{"turn_id": r["message_id"], "session_id": r["session_id"],
                           "role": "buddy" if r["role"] == "assistant" else "student", "text": r["text"],
                           "at": r["at"].isoformat(), "cards": [card(a) for a in r["cards"]]}
                          for r in rows], "more": more}

    def forget(self, sid: str) -> dict[str, int]:
        with self._student_lock(sid):
            self.cards.invalidate(sid)
            if self.mood:  # MOOD
                self.mood.forget(sid)
            return self.store.forget(sid)

    def _reply(self, sid: str, session_id: str, turn_id: str, out: Turn) -> dict[str, Any]:
        self.progress.end(sid)
        now = self.clock()
        text = out.text.strip() or ("Please check the card below." if out.cards else "I don't have an answer.")
        text = self._show(text)
        cards = [self._shown_card(c) for c in out.cards]
        m = self.store.add_message(sid, session_id, "assistant", text, now=now, turn_id=turn_id)
        return {"msg_id": m["message_id"], "turn_id": turn_id, "session_id": session_id, "text": text,
                "cards": cards, "citations": out.citations, "return_line": None, "created_at": iso(now),
                **({"client_actions": out.client_actions} if out.client_actions else {})}

    def _show(self, s: str) -> str:
        """The one way out to the student: ids become names, stream codes and raw timestamps become words, and a tool
        name the model let slip becomes what the tool does."""
        tools = [*self.gw.tool_specs(), *catalog.CHAT_TOOLS, *catalog.TIMER_TOOLS]
        return catalog.plain(catalog.named(catalog.no_tools(s, tools), self._id_names()))

    def _shown_card(self, c: dict[str, Any]) -> dict[str, Any]:
        return {**c, "title": self._show(c["title"]), "summary_lines": [self._show(x) for x in c["summary_lines"]]}

    def _id_names(self) -> dict[str, str]:
        """Skill and goal ids to display names, from the gateway's catalogue (kept once it has been read)."""
        if not self._names:
            for what in ("skills", "goals"):
                env = self.gw.execute("recommendation.catalogue", {"what": what})
                for row in ((env.get("result") or {}).get(what) or []) if env.get("ok") else []:
                    if row.get("id") and row.get("name"):
                        self._names[str(row["id"])] = str(row["name"])
        return self._names

    def _for_model(self, tool: str, res: Any) -> str:
        """A tool result as sent to the model: codes in words, and the names of the ids it holds, first so that a
        long result cut short keeps them."""
        res = catalog.slim_traces(catalog.in_words(res))
        if isinstance(res, dict) and tool != "recommendation.catalogue":  # the catalogue lists names itself
            found = catalog.ids_in(json.dumps(res, default=str), self._id_names())
            if found:
                res = {"names": found, **res}
        if tool == "recommendation.catalogue" and isinstance(res, dict) and res.get("goals"):
            res = {"goals": [{"id": g["id"], "name": g["name"], "tags": g.get("tags"), "needs": [
                f"{r['skill_id']} {r['target_level']:g}" + ("" if r.get("essential", True) else " optional")
                for r in g.get("requirements") or []]} for g in res["goals"]]}
        return _clip(json.dumps(res, default=str, separators=(",", ":")), self.s.tool_result_chars)

    def _open_quiz(self, ctx: Ctx) -> str:
        """The quiz plan the student may be answering ("1", "yes"). Earlier tool results are not resent, so without
        this the topic ids behind the list or the prerequisite question are lost. Closed once the quiz is added."""
        for r in reversed(self.store.session_messages(ctx.sid, ctx.session_id, roles=("tool",))):
            if r["turn_id"] == ctx.turn_id or not r["tool_ok"]:
                continue
            if r["tool_name"] == "quiz.add_topic_quiz":
                break
            if r["tool_name"] not in ("quiz.plan_topic", "quiz.pick_topic"):
                continue
            res = r["tool_result"] or {}
            res = res.get("result", res)
            if res.get("status") == "CHOOSE":
                res = {"status": "CHOOSE", "choices": [{"number": i, "topic_id": c.get("topic_id"),
                                                        "title": c.get("title"), "course_code": c.get("course_code")}
                                                       for i, c in enumerate(res.get("choices") or [], 1)]}
            elif res.get("status") != "ASK":
                break
            return ("\n\nTHE QUIZ CHOICE you asked the student about (from quiz.plan_topic; a number or yes / no "
                    "answers it): " + json.dumps(res, default=str))
        return ""

    # ================================================================== main agent
    def _main_turn(self, ctx: Ctx, text: str, pasted: list[Any], ui: dict[str, Any], notes: list[str],
                   screened: Optional[Screened] = None) -> Turn:
        ctx.text = text
        system = prompts.main_system(self.skills.index(), prompts.subagent_index(self.agents))
        # skills loaded earlier in this chat: their instructions ride in the system prompt, so a follow-up does not
        # spend a model round trip on load_skill again (earlier tool results are not resent, D138)
        loaded = [sk for sk in (self.skills.get(n) for n in self._loaded(ctx)) if sk is not None]
        if loaded:
            system += prompts.loaded_skills_block(loaded)
        system += self._db_map(ctx.sid)
        history = self._history(ctx)
        state = catalog.annotated(self.cards.render(ctx.sid), self._id_names())
        state += self._open_quiz(ctx)
        note = self._tool_note(ctx)  # what the tools returned earlier in this chat: so they are not called again
        if note:
            state += "\n\nTOOLS ALREADY CALLED EARLIER IN THIS CHAT (time, tool, key arguments -> gist):\n" + note
        user = prompts.user_block(state, text, pasted, ui, notes, self.s.pasted_chars)
        messages = [{"role": "system", "content": system}] + history + [{"role": "user", "content": user}]
        gate = _once(lambda: self.guard.verdict(screened)) if self.guard and screened else None
        reply = self._loop(ctx, messages, self._route(screened), self.s.max_steps, gate)
        if self.s.grounding_check:
            reply = self._grounded(ctx, messages, reply)
        follow_ups: list[str] = []
        if not ctx.canned:
            if self._wants_review(ctx):  # the check also gives the chips: one call
                reply, follow_ups = self._checked(ctx, messages, text, reply)
            elif self.s.follow_ups and not ctx.cards and any(t["tool"] != "load_skill" for t in ctx.trace):
                # not checked but tools were used: a short chips call, never held for long (the reply is already shown)
                try:
                    follow_ups = self.pool.submit(self._follow_ups, ctx, text, reply).result(timeout=FOLLOW_UP_WAIT_S)
                except FutureTimeout:
                    follow_ups = []
        reply = self._label_unbacked(ctx, plain_text(reply))
        cards = ctx.cards or ([self._follow_up_card(ctx, follow_ups)] if follow_ups else [])
        read = {t["tool"]: catalog.source_of(t["tool"]) for t in ctx.trace if t["ok"] and not t["proposed"]}
        return Turn(text=reply, cards=cards, client_actions=ctx.client_actions,
                    citations=[{"id": t, "source": src} for t, src in read.items() if src])

    def _route(self, screened: Optional[Screened]) -> Backend:
        """The model for this turn: the simple one when the guard model, which already reads the message, judged it
        a lookup (CHAT_ROUTING). It waits for the guard here, while the state card has been read in the meantime.
        Any doubt, a failed guard or no simple model: the main model."""
        small = self.simple or (self.sub if not self.sub.offline else None)
        if not (self.s.routing and self.guard and screened and small and not small.offline):
            return self.main
        simple = self.guard.simple(screened)
        trace.event("route", "simple" if simple else "main", {"simple": simple})
        return small if simple else self.main

    def _wants_review(self, ctx: Ctx) -> bool:
        """CHAT_REVIEW: ``reads`` (default) = a turn that read facts and made no card, ``writes`` = only a turn that
        made a card, ``tools`` = any turn that used a tool, ``off``. A card is built by code and changes nothing until
        tapped, so under ``reads`` a card turn is not held up by a check (it was 43% of such a turn, 6-9 Dec); the
        grounding check (_grounded) still runs on every reply."""
        mode = self.s.review_mode
        used = [t for t in ctx.trace if t["tool"] != "load_skill"]
        if mode == "off":
            return False
        if mode == "tools":
            return bool(used)
        if mode == "writes":
            return any(t["proposed"] for t in ctx.trace)
        return bool(used) and not ctx.cards and not any(t["proposed"] for t in ctx.trace)

    def _judge(self) -> Backend:
        return self.reviewer or (self.sub if not self.sub.offline else self.main)

    def _follow_ups(self, ctx: Ctx, text: str, reply: str) -> list[str]:
        with trace.purpose("follow_ups"):
            return make_follow_ups(self._judge(), text, ctx.trace, reply)

    def _checked(self, ctx: Ctx, messages: list[dict[str, Any]], question: str, reply: str) -> tuple[str, list[str]]:
        """A second model reads the draft against this turn's tool results, each as long as the main model saw it.
        A real problem sends the main agent back once with the problem named."""
        judge = self._judge()
        card = self.cards.render(ctx.sid)
        for attempt in range(2):
            self.progress.say(ctx.sid, "review", STEPS["review"])
            with trace.purpose("review"):
                rv = review(judge, card, question, ctx.trace, reply, self.s.tool_result_chars)
            trace.event("review", "verdict", {"ok": rv.ok, "problem": rv.problem, "follow_ups": rv.follow_ups,
                                              "attempt": attempt})
            if rv.ok or attempt:
                if not rv.ok:
                    log.warning("reply still failed its check after one fix: %s", rv.problem)
                return reply, rv.follow_ups
            messages += [{"role": "assistant", "content": reply},
                         {"role": "user", "content": prompts.data_block("REVIEWER NOTE", rv.problem) + "\n"
                          + prompts.FIX_NOTE}]
            self.progress.draft(ctx.sid, "")  # the first draft is being rewritten: stop showing it
            reply = self._loop(ctx, messages, self.main, self.s.max_steps)
            if ctx.canned:
                break
        return reply, []

    def _follow_up_card(self, ctx: Ctx, follow_ups: list[str]) -> dict[str, Any]:
        return {"card_id": f"fu_{ctx.turn_id}", "title": "You could ask next", "summary_lines": [],
                "options": [{"option_id": u, "label": u} for u in follow_ups],
                "expires_at": iso(self.clock() + timedelta(days=1)), "kind": "FOLLOW_UP", "label": None,
                "tier": "T0", "source": "BUDDY"}


    @staticmethod
    def _label_unbacked(ctx: Ctx, reply: str) -> str:
        """D135, decided by code from the knowledge tool's own flags. Only when the database did not back the answer:
        a database-specific question gets only "not in the database" (no model words); a general one keeps the
        model's general explanation under a fixed label. A turn that also proposed a change is left as it is."""
        k = ctx.knowledge
        if not k or k.get("skipped") or k.get("backed", True) or ctx.cards:
            return reply
        if not k.get("general_ok"):
            return " ".join(x for x in (prompts.NOT_IN_DATABASE, k.get("empty_text") or "") if x).strip()
        body = reply.strip()
        if body.startswith(prompts.GENERAL_LABEL):
            return body
        return f"{prompts.GENERAL_LABEL}\n{body}" if body else prompts.NOT_IN_DATABASE

    # ================================================================== knowledge (D134)
    def _knowledge_args(self, ctx: Ctx, spec: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
        out = inject(spec, args, ctx.sid, iso(self.clock()))
        if ctx.text:
            out["turn_text"] = ctx.text[:1000]
        return out

    def _grounded(self, ctx: Ctx, messages: list[dict[str, Any]], reply: str) -> str:
        """Every course code and engine id in the reply must appear in something this turn read: the state card,
        the student's words, earlier replies, or a tool result. A sentence that still carries an unknown name is
        dropped by code: no second model call (it never fired in the chat.trace of D187's day, and the retry cost a
        whole extra main-model loop)."""
        self.progress.say(ctx.sid, "facts", STEPS["facts"])
        known = self._id_names()  # ids the catalogue holds are real, and the reply shows them as names
        bad = [n for n in self._unknown_names(messages, reply) if n not in known]
        if not bad:
            return reply
        trace.event("grounding", "unknown_names", {"names": bad})
        kept = [s for s in re.split(r"(?<=[.!?])\s+|\n", reply) if s.strip() and not any(b in s for b in bad)]
        return " ".join(kept) or "I couldn't confirm that from my data, so I won't guess. Could you ask it another way?"

    @staticmethod
    def _unknown_names(messages: list[dict[str, Any]], reply: str) -> list[str]:
        names = list(dict.fromkeys(GROUNDED_TOKENS.findall(reply or "")))
        if not names:
            return []
        # what the model read: everything but its own tool-call requests (a name it made up and passed to a tool
        # is not evidence; the tool's answer is)
        seen = "\n".join(str(m.get("content") or "") for m in messages
                          if not (m.get("role") == "assistant" and m.get("tool_calls")))
        low = seen.lower()
        return [n for n in names if n.lower() not in low]

    def _history(self, ctx: Ctx) -> list[dict[str, Any]]:
        """This session before this turn: the last ``recent_turns`` exchanges word for word. Only appended to from
        one turn to the next, so the provider can reuse it from its cache. Older sessions are found with the
        chat-history tools."""
        rows = [r for r in self.store.session_messages(ctx.sid, ctx.session_id, roles=("student", "assistant"))
                if r["turn_id"] != ctx.turn_id and not r["text"].startswith("[card ")]
        out = []
        for r in rows[-2 * self.s.recent_turns:]:
            if r["role"] == "student":
                out.append({"role": "user", "content": prompts.data_block("STUDENT MESSAGE (earlier)", r["text"])})
            else:
                out.append({"role": "assistant", "content": r["text"]})
        return out

    def _tool_note(self, ctx: Ctx, keep: int = 30, gist: int = 160) -> str:
        """One line per earlier tool call (the last ``keep``): when, tool, key arguments, a short result."""
        tools = [r for r in self.store.session_messages(ctx.sid, ctx.session_id, roles=("tool",))
                 if r["turn_id"] != ctx.turn_id]
        lines: list[str] = []
        for r in tools:
            if r["tool_name"] in ("load_skill", "chat.search", "chat.get") or not r["tool_ok"]:
                continue
            res = r["tool_result"] or {}
            res = res.get("result", res) if isinstance(res, dict) else res
            if isinstance(res, dict):
                res = {k: v for k, v in res.items() if k not in ("student_id", "ok", "tool")}
            args = {k: v for k, v in (r["tool_args"] or {}).items() if k not in INJECTED_ARGS}
            line = (f"{r['at']:%d %b %H:%M} {r['tool_name']}({_clip(json.dumps(args, default=str), 80)}) -> "
                    f"{_clip(json.dumps(res, default=str), gist)}")
            lines.append(line)
        return "\n".join(lines[-keep:])

    # ================================================================== the loop (main agent and subagents)
    def _loop(self, ctx: Ctx, messages: list[dict[str, Any]], backend: Backend, max_steps: int,
              gate: Any = None) -> str:
        """``gate``: the guard's verdict, asked after the first model call (it ran beside it) and before anything
        that call asked for runs. A stopped turn gets the guard's reply; otherwise the tone note joins the
        instructions, and a first answer written before a gentler tone was known is written again."""
        for step in range(max_steps):
            last = step == max_steps - 1 and max_steps > 1 and ctx.agent_id is None and self.s.last_step_note
            self.progress.say(ctx.sid, "helper" if ctx.agent_id else "think",
                              STEPS["helper" if ctx.agent_id else "think"])
            tools = self._tool_schemas(ctx)
            try:
                comp = backend.complete(messages + [{"role": "user", "content": prompts.LAST_STEP}] if last
                                        else messages, tools, on_text=self._streamer(ctx, gate))
            except Exception as e:  # noqa: BLE001  a model failure is an answer, never a crashed turn
                log.exception("model call failed")
                stop = gate()[0] if gate else None
                ctx.canned = True
                return stop or f"Sorry, I couldn't reach the chat model just now ({type(e).__name__}). Nothing was changed."
            if gate is not None:
                stop, tone, gentle = gate()  # memoised (_streamer may have asked already)
                gate = None
                trace.event("guard", "verdict", {"stop": stop, "tone": tone, "gentle": gentle})
                if stop:
                    ctx.canned = True
                    return stop
                if tone:
                    messages[0] = {**messages[0], "content": f"{messages[0]['content']}\nTONE FOR THIS REPLY: {tone}"}
                if gentle and not comp.tool_calls:
                    continue
            if not comp.tool_calls:
                return comp.text
            messages.append(_assistant_message(comp))
            results = self._run_calls(ctx, comp.tool_calls)
            for call, res in zip(comp.tool_calls, results):
                messages.append({"role": "tool", "tool_call_id": call.id,
                                 "content": self._for_model(tool_name(call.name), res)})
            if ctx.new_skills:  # loaded by code when one of their tools was first used: their rules apply from now
                messages[0] = {**messages[0], "content": messages[0]["content"]
                               + prompts.loaded_skills_block(ctx.new_skills)}
                ctx.new_skills = []
        ctx.canned = True
        return ("I couldn't finish that in one go. Here is what I have so far; ask me to continue."
                if ctx.agent_id is None else "")

    _DB_MAP_TTL_S = 600

    def _db_map(self, sid: str) -> str:
        """What the knowledge base holds (views, what a row is, columns), in the instructions so that a database
        question needs no knowledge.schema step first. The same for every student, so it is fetched once every few
        minutes and sits in the cached part of the prompt. Empty when the gateway has no knowledge.sql."""
        if "knowledge.schema" not in self.gw.tool_specs():
            return ""
        now = time.monotonic()
        got = getattr(self, "_db_map_cache", None)
        if got and now - got[0] < self._DB_MAP_TTL_S:
            return got[1]
        env = self.gw.execute("knowledge.schema", {"student_id": sid})
        res = env.get("result") if isinstance(env, dict) and env.get("ok") else None
        text = ("\nDATABASE VIEWS (for knowledge.sql; knowledge.schema views=[...] shows a column's real values):\n"
                f"{res['views']}\n{res['how']}\n") if isinstance(res, dict) and res.get("views") else ""
        if text:
            self._db_map_cache = (now, text)
        return text

    def _streamer(self, ctx: Ctx, gate: Any) -> Any:
        """The callback that shows the reply in the progress line while it is written, or None when what is
        written may not be what the student gets: a subagent, a turn that will be checked (_wants_review) or a
        database answer that will be relabelled (_label_unbacked). The guard's verdict is asked at the first words,
        so a turn it stops, or one it wants gentler, never shows them."""
        if not self.s.stream or ctx.agent_id is not None or self._wants_review(ctx):
            return None
        k = ctx.knowledge
        if k and not k.get("skipped") and not k.get("backed", True):
            return None
        allowed: list[bool] = []

        def show(text: str) -> None:
            if not allowed:
                ok = True
                if gate is not None:
                    stop, _, gentle = gate()
                    ok = not stop and not gentle
                allowed.append(ok)
            if allowed[0]:
                self.progress.draft(ctx.sid, plain_text(text))
        return show

    def _auto_load(self, ctx: Ctx, name: str) -> Optional[Any]:
        """Every tool is offered from the first step; a skill's rules join the instructions the first time one of
        its tools is used, recorded as a load_skill call so they stay loaded for the chat (store.loaded_skills).
        Saves the model step load_skill used to cost (24 of 65 turns, about 7 s each, 6-9 Dec). Returns the skill
        when it was loaded now."""
        if ctx.agent_id is not None:
            return None
        owners = [sk for sk in self.skills.skills.values() if name in sk.tools]
        if not owners:
            return None
        with self._skill_lock:  # two reads of one skill in one response: loaded once
            loaded = set(self._loaded(ctx)) | {x.name for x in ctx.new_skills}
            if any(sk.name in loaded for sk in owners):
                return None
            sk = owners[0]
            ctx.new_skills.append(sk)
        self.store.add_message(ctx.sid, ctx.session_id, "tool", now=self.clock(), turn_id=ctx.turn_id,
                               tool_name="load_skill", tool_args={"name": sk.name, "by": "code"}, tool_ok=True,
                               tool_result={"ok": True, "skill": sk.name}, duration_ms=0)
        trace.event("skill", "auto_load", {"skill": sk.name, "tool": name})
        return sk

    def _loaded(self, ctx: Ctx) -> list[str]:
        if ctx.subagent_type:
            d = self.agents[ctx.subagent_type]
            return list(d.skills) + self.store.loaded_skills(ctx.sid, ctx.session_id, ctx.agent_id)
        return self.store.loaded_skills(ctx.sid, ctx.session_id)

    def _available(self, ctx: Ctx) -> list[str]:
        """Tool names the model may call now: built-ins plus the tools of loaded skills."""
        names = ["load_skill"] + (["spawn_agent", "agent_status"] + (["recall_memory"] if self.memory else [])
                                  + (list(self.mood.TOOLS) if self.mood else [])  # MOOD
                                  + [t for t in (KNOWLEDGE, *KNOWLEDGE_SQL) if t in self.gw.tool_specs()]
                                  if ctx.agent_id is None else [])
        # the main agent is offered every skill's tools (rules load on first use, _auto_load); a subagent only its own
        skill_tools = self.skills.tools_of(list(self.skills.skills) if ctx.agent_id is None else self._loaded(ctx))
        if ctx.allowed is not None:  # a subagent: its type's list decides, whatever skill it loads
            skill_tools = [t for t in skill_tools if t in ctx.allowed]
        return list(dict.fromkeys(names + skill_tools))

    def _tool_schemas(self, ctx: Ctx) -> list[dict[str, Any]]:
        specs = self.gw.tool_specs()
        out = []
        for name in self._available(ctx):
            if name in BUILTIN_TOOLS or (self.mood and name in self.mood.TOOLS):
                t = BUILTIN_TOOLS.get(name) or self.mood.TOOLS[name]  # MOOD
                d, params = t["description"], t["parameters"]
            elif name in catalog.CHAT_TOOLS:
                d, params = catalog.CHAT_TOOLS[name]["description"], catalog.CHAT_TOOLS[name]["parameters"]
            elif name in catalog.TIMER_TOOLS:
                d, params = catalog.TIMER_TOOLS[name]["description"], catalog.TIMER_TOOLS[name]["parameters"]
            elif name in specs:
                spec = specs[name]
                d, params = spec["description"], model_schema(spec)
                if catalog.needs_card(name, spec) and ctx.agent_id is None:
                    d = "[WRITE: shown to the student as a card; runs only on their yes] " + d
            else:
                continue
            out.append({"type": "function", "function": {"name": fn_name(name), "description": d,
                                                          "parameters": params}})
        return out

    def _run_calls(self, ctx: Ctx, calls: list[ToolCall]) -> list[Any]:
        """One model response's tool calls. Independent reads run at the same time; spawns run as one batch;
        writes (cards) run one after another so TARGET_BUSY is decided in order."""
        spawns = [i for i, c in enumerate(calls) if tool_name(c.name) == "spawn_agent"]
        results: list[Any] = [None] * len(calls)
        if len(spawns) > self.s.max_parallel_subagents:
            for i in spawns[self.s.max_parallel_subagents:]:
                results[i] = _err("TOO_MANY_SUBAGENTS", f"at most {self.s.max_parallel_subagents} at once")
            spawns = spawns[:self.s.max_parallel_subagents]
        specs = self.gw.tool_specs()
        parallel = [i for i, c in enumerate(calls) if results[i] is None and i not in spawns
                    and not (tool_name(c.name) in specs and catalog.needs_card(tool_name(c.name), specs[tool_name(c.name)]))]
        futures = {i: self.pool.submit(self._one_call, ctx, calls[i]) for i in parallel}
        futures.update({i: self.pool.submit(self._one_call, ctx, calls[i]) for i in spawns})
        for i, c in enumerate(calls):
            if results[i] is None and i not in futures:
                results[i] = self._one_call(ctx, c)
        for i, f in futures.items():
            results[i] = f.result()
        return results

    def _one_call(self, ctx: Ctx, call: ToolCall) -> Any:
        name = tool_name(call.name)
        args = call.arguments
        spec = self.gw.tool_specs().get(name)
        self.progress.say(ctx.sid, "tool", tool_line(name, bool(spec) and catalog.needs_card(name, spec)
                                                     and ctx.agent_id is None))
        t0 = time.perf_counter()
        if call.bad_json is not None:
            res = _err("INVALID_ARGUMENTS", "arguments were not valid JSON")
        else:
            try:
                res = self._dispatch(ctx, name, args)
            except Exception as e:  # noqa: BLE001  one broken call never ends the turn
                log.exception("tool %s failed", name)
                res = _err("INTERNAL_ERROR", f"{type(e).__name__}: {e}")
        ok = not (isinstance(res, dict) and res.get("ok") is False)
        ms = int((time.perf_counter() - t0) * 1000)
        trace.tool_line(name, args, ok, ms, res, ctx.agent_id)
        if ctx.agent_id is None:
            ctx.trace.append({"tool": name, "args": args, "ok": ok, "result": res,
                              "proposed": isinstance(res, dict) and bool(res.get("proposed"))})
        self.store.add_message(ctx.sid, ctx.session_id, "tool", now=self.clock(), turn_id=ctx.turn_id,
                               agent_id=ctx.agent_id, tool_name=name, tool_args=args, tool_ok=ok,
                               tool_result=_for_log(res), duration_ms=ms)
        return res

    def _dispatch(self, ctx: Ctx, name: str, args: dict[str, Any]) -> Any:
        if name not in self._available(ctx):
            if name in self.gw.tool_specs() or name in catalog.CHAT_TOOLS or name in catalog.TIMER_TOOLS:
                owners = [s.name for s in self.skills.skills.values() if name in s.tools]
                hint = f"; load one of the skills {owners} first" if owners and ctx.allowed is None else ""
                return _err("TOOL_NOT_LOADED", f"{name} is not available now{hint}")
            return _err("UNKNOWN_TOOL", f"no tool {name}")
        sk = self._auto_load(ctx, name)
        if sk is not None:
            spec = self.gw.tool_specs().get(name)
            if spec is not None and catalog.needs_card(name, spec):
                # a change is proposed only under its skill's rules: they are in the instructions now; one more step
                return _err("SKILL_RULES_LOADED", f"The rules of the {sk.name} skill are now in your instructions. "
                                                   f"Check the call against them, then call {name} again.")
        if name == "load_skill":
            s = self.skills.get(str(args.get("name")))
            if s is None:
                return _err("UNKNOWN_SKILL", f"skills are: {sorted(self.skills.skills)}")
            return {"ok": True, "skill": s.name, "instructions": s.body, "tools_unlocked": list(s.tools)}
        if name == "spawn_agent":
            return self._spawn(ctx, args)
        if name == "recall_memory":
            return self.memory.search(ctx.sid, str(args.get("query") or "")) if self.memory else \
                _err("NO_MEMORY", "memory is not connected")
        if self.mood and name in self.mood.TOOLS:  # MOOD
            return self.mood.set_tracking(ctx.sid, bool(args.get("on")))
        if name == "agent_status":
            r = self.store.get_run(ctx.sid, str(args.get("agent_id")))
            return {"ok": True, "status": r["status"], "type": r["type"], "result": r["result"]} if r else \
                _err("NOT_FOUND", "no such subagent for this student")
        if name in catalog.CHAT_TOOLS:
            return {"ok": True, "result": self._chat_tool(ctx, name, args)}
        if name in catalog.TIMER_TOOLS:
            return self._timer_tool(ctx, name, args)
        if name in catalog.CHAT_FORBIDDEN:  # even if a skill lists it: the rule is in code, not in the prompt
            return _err("NOT_FROM_CHAT", catalog.CHAT_FORBIDDEN[name])
        spec = self.gw.tool_specs()[name]
        if name == "assessment.get_item":
            args = {k: v for k, v in args.items() if k != "include_key"}  # the student view only: no answer keys
        if name == "assessment.submit_attempt" and isinstance(args.get("submission"), dict):
            # timing is the server's, like ``now``: the engine takes t_shown from when it served the item
            sub = {k: v for k, v in args["submission"].items() if k not in ("response_time_s", "t_shown", "t_submitted")}
            args = {**args, "submission": {**sub, "t_submitted": iso(self.clock())}}
        if catalog.needs_card(name, spec):
            if ctx.agent_id is not None and name not in catalog.SUBAGENT_ALLOWED_WRITES:
                return _err("SUBAGENT_NO_WRITE", "subagents never write: return it in proposals instead")
            if ctx.agent_id is None:
                return self._propose(ctx, name, args)
        if name == KNOWLEDGE or name == "knowledge.sql":
            env = self.gw.execute(name, self._knowledge_args(ctx, spec, args) if name == KNOWLEDGE
                                  else inject(spec, args, ctx.sid, iso(self.clock())))
            if ctx.agent_id is None and isinstance(env, dict) and env.get("ok") and isinstance(env.get("result"), dict):
                ctx.knowledge = env["result"]  # the latest lookup decides the label (D135)
            return env
        return self.gw.execute(name, inject(spec, args, ctx.sid, iso(self.clock())))

    def _propose(self, ctx: Ctx, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            row = self.actions.propose(ctx.sid, ctx.session_id, tool, args)
        except ProposalRefused as e:
            return _err(e.code, str(e))
        ctx.cards.append(card_json(row))
        return {"ok": True, "proposed": True, "card_id": row["action_id"], "title": row["title"],
                "summary_lines": row["summary_lines"],
                "note": "Shown to the student as a card. NOTHING has changed yet: it runs only if they tap yes. "
                        "Tell them in one or two sentences what the card will do."}

    def _chat_tool(self, ctx: Ctx, name: str, a: dict[str, Any]) -> Any:
        if name == "chat.search":
            return self.store.search(ctx.sid, str(a["query"]), a.get("from"), a.get("to"), a.get("role"),
                                     int(a.get("limit") or 10))
        if name == "chat.get":
            return self.store.around(ctx.sid, str(a["session_id"]), int(a["around_seq"]), int(a.get("before") or 5),
                                     int(a.get("after") or 5))
        if name == "chat.sessions":
            return self.store.sessions(ctx.sid, a.get("from"), a.get("to"), int(a.get("limit") or 20))
        return self.store.changes(ctx.sid, a.get("from"), a.get("to"), a.get("target"), int(a.get("limit") or 30))

    def _timer_tool(self, ctx: Ctx, name: str, a: dict[str, Any]) -> dict[str, Any]:
        """Read or control the UI focus timer and sync the backend study session (workbook.*_study)."""
        specs = self.gw.tool_specs()
        ui_timer = ctx.ui_context.get("focus_timer") if isinstance(ctx.ui_context.get("focus_timer"), dict) else {}

        def _gw(tool: str, extra: dict[str, Any]) -> dict[str, Any]:
            spec = specs.get(tool)
            if spec is None:
                return {"ok": False, "error": "UNKNOWN_TOOL"}
            return self.gw.execute(tool, inject(spec, extra, ctx.sid, iso(self.clock()), student_requested=True))

        def _clamp(v: Any, lo: int, hi: int) -> Optional[int]:
            if v is None or isinstance(v, bool):
                return None
            try:
                n = round(float(v))
            except (TypeError, ValueError):
                return None
            return min(hi, max(lo, n))

        def _stop_session(note: str = "") -> tuple[bool, Optional[float]]:
            if "workbook.stop_study" not in specs:
                return False, None
            env = _gw("workbook.stop_study", {"actor": "student", **({"note": note} if note else {})})
            if not env.get("ok"):
                return False, None
            mins = (env.get("result") or {}).get("minutes")
            return True, float(mins) if mins is not None else None

        def _start_session(course_code: Optional[str] = None, topic: str = "") -> tuple[bool, Optional[str], Optional[str]]:
            if "workbook.start_study" not in specs:
                return False, None, None
            extra: dict[str, Any] = {"actor": "student"}
            if course_code:
                extra["course_code"] = course_code
            if topic:
                extra["topic"] = topic
            env = _gw("workbook.start_study", extra)
            if not env.get("ok"):
                return False, None, None
            res = env.get("result") or {}
            return True, res.get("session_id"), res.get("started_at")

        if name == "timer.status":
            running = None
            if "workbook.list_study" in specs:
                env = _gw("workbook.list_study", {"limit": 5})
                if env.get("ok"):
                    running = (env.get("result") or {}).get("running")
            return {"ok": True, "timer": ui_timer or None, "running_session": running}

        if name in ("timer.start", "timer.configure"):
            raw_mode = a.get("mode")
            if raw_mode is not None and raw_mode not in ("countdown", "pomodoro", "stopwatch"):
                return _err("INVALID_ARGUMENTS", "mode must be countdown, pomodoro, or stopwatch")
            mode = raw_mode or (
                "pomodoro" if (a.get("short_break_minutes") is not None or a.get("long_break_minutes") is not None)
                else "countdown" if a.get("minutes") is not None
                else ui_timer.get("mode") or "countdown"
            )
            if mode not in ("countdown", "pomodoro", "stopwatch"):
                mode = "countdown"
            max_min = 120 if mode == "pomodoro" else 240
            minutes = _clamp(a.get("minutes"), 1, max_min)
            short_b = _clamp(a.get("short_break_minutes"), 1, 60)
            long_b = _clamp(a.get("long_break_minutes"), 1, 90)
            sound = a.get("sound") if isinstance(a.get("sound"), bool) else None
            cmd: dict[str, Any] = {"type": "focus_timer", "action": "start" if name == "timer.start" else "configure",
                                  "mode": mode}
            if minutes is not None:
                cmd["minutes"] = minutes
            if short_b is not None:
                cmd["short_break_minutes"] = short_b
            if long_b is not None:
                cmd["long_break_minutes"] = long_b
            if sound is not None:
                cmd["sound"] = sound

            if name == "timer.configure":
                ctx.client_actions.append(cmd)
                return {"ok": True, "action": "configure", **{k: v for k, v in cmd.items() if k not in ("type", "action")}}

            if "workbook.list_study" in specs:
                env = _gw("workbook.list_study", {"limit": 5})
                if env.get("ok") and (env.get("result") or {}).get("running"):
                    _stop_session()
            course_code = str(a["course_code"]).strip().upper() if a.get("course_code") else None
            topic = str(a.get("topic") or "").strip()[:200]
            synced, session_id, started_at = _start_session(course_code, topic)
            cmd["session_synced"] = synced
            if started_at:
                cmd["started_at"] = started_at
            ctx.client_actions.append(cmd)
            eff_min = minutes
            if eff_min is None and mode != "stopwatch":
                eff_min = (ui_timer.get("pomodoro") or {}).get("focus", 25) if mode == "pomodoro" \
                    else ui_timer.get("countdown", 25)
            return {"ok": True, "action": "start", "mode": mode, "minutes": eff_min,
                    "short_break_minutes": short_b, "long_break_minutes": long_b,
                    "session_id": session_id, "started_at": started_at}

        if name == "timer.pause":
            if ui_timer and ui_timer.get("status") == "idle":
                return _err("NOT_RUNNING", "no focus timer is running")
            if ui_timer and ui_timer.get("status") == "paused":
                return {"ok": True, "action": "pause", "already_paused": True}
            stopped, saved = _stop_session()
            ctx.client_actions.append({"type": "focus_timer", "action": "pause", "session_synced": stopped,
                                       **({"saved_minutes": saved} if saved is not None else {})})
            return {"ok": True, "action": "pause", "saved_minutes": saved}

        if name == "timer.resume":
            if ui_timer and ui_timer.get("status") == "running":
                return {"ok": True, "action": "resume", "already_running": True}
            if ui_timer and ui_timer.get("status") != "paused":
                return _err("NOT_PAUSED", "the focus timer is idle; use timer.start to start it")
            phase = ui_timer.get("phase") or "focus"
            synced, session_id, started_at = _start_session() if phase == "focus" else (False, None, None)
            cmd = {"type": "focus_timer", "action": "resume", "session_synced": synced}
            if started_at:
                cmd["started_at"] = started_at
            ctx.client_actions.append(cmd)
            return {"ok": True, "action": "resume", "phase": phase, "session_id": session_id}

        if name == "timer.stop":
            note = str(a.get("note") or "").strip()[:2000]
            stopped, saved = _stop_session(note)
            if ui_timer and ui_timer.get("status") == "idle" and not stopped:
                return {"ok": True, "action": "stop", "already_idle": True, "saved_minutes": None}
            ctx.client_actions.append({"type": "focus_timer", "action": "stop", "session_synced": stopped,
                                       **({"saved_minutes": saved} if saved is not None else {})})
            return {"ok": True, "action": "stop", "saved_minutes": saved}

        if name == "timer.skip":
            if ui_timer and ui_timer.get("mode") == "stopwatch":
                return _err("CANNOT_SKIP", "stopwatch mode has no phases to skip")
            if ui_timer and ui_timer.get("status") == "idle":
                return _err("NOT_RUNNING", "no focus timer is running")
            ctx.client_actions.append({"type": "focus_timer", "action": "skip"})
            return {"ok": True, "action": "skip"}

        return _err("UNKNOWN_TOOL", f"no tool {name}")

    # ================================================================== subagents (section 7)
    def _spawn(self, ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
        typ = str(args.get("type"))
        d = self.agents.get(typ)
        if d is None:
            return _err("UNKNOWN_SUBAGENT", f"types are: {sorted(self.agents)}")
        if self.sub.offline:
            return _err("NO_SUBAGENT_MODEL", "no subagent model is configured (CHAT_SUBAGENT_MODEL is a placeholder); "
                                             "do the work yourself with the skills' tools")
        agent_id = new_id("ag")
        bg = bool(args.get("background", d.background))
        self.store.create_run({"agent_id": agent_id, "session_id": ctx.session_id, "student_id": ctx.sid,
                               "type": typ, "task": str(args.get("task", "")), "inputs": args.get("inputs") or {},
                               "background": bg, "started_at": self.clock()})
        sub = Ctx(sid=ctx.sid, session_id=ctx.session_id, turn_id=ctx.turn_id, agent_id=agent_id,
                  subagent_type=typ, allowed=self._subagent_tools(typ))
        job = self.background.submit(self._run_subagent, sub, str(args.get("task", "")), args.get("inputs") or {})
        if bg:
            return {"ok": True, "agent_id": agent_id, "status": "running",
                    "note": "Runs in the background; its result is shown at the student's next message. Tell the "
                            "student it is being prepared. Do not wait for it."}
        try:
            return job.result(timeout=self.s.subagent_timeout_s)
        except FutureTimeout:
            self.store.finish_run(agent_id, "timeout", None, self.clock())
            return _err("TIMEOUT", f"subagent {typ} did not finish in {self.s.subagent_timeout_s:.0f} s")

    def _subagent_tools(self, typ: str) -> set[str]:
        d = self.agents[typ]
        specs = self.gw.tool_specs()
        out = set()
        for t in self.skills.tools_of(list(d.skills)):
            spec = specs.get(t)
            if t in catalog.CHAT_TOOLS or (spec is not None and (not catalog.is_write(spec)
                                                                  or t in catalog.SUBAGENT_ALLOWED_WRITES)):
                out.add(t)
        return out

    def _run_subagent(self, ctx: Ctx, task: str, inputs: dict[str, Any]) -> dict[str, Any]:
        d = self.agents[ctx.subagent_type or ""]
        bodies = [self.skills.get(n) for n in d.skills]
        system = prompts.subagent_system(d, [b for b in bodies if b is not None])
        user = prompts.data_block("TASK FROM THE MAIN AGENT", task) + "\n\n" + \
            prompts.data_block("INPUTS", json.dumps(inputs, default=str))
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        status, result = "error", None
        trace.bind(ctx.sid, ctx.session_id, ctx.turn_id or "", ctx.agent_id, purpose=f"subagent:{ctx.subagent_type}")
        try:
            text = self._loop(ctx, messages, self.sub, self.s.max_subagent_steps)
            result = self._check_subagent_output(text)
            if result is None:  # one retry with the error (plan 7)
                messages += [{"role": "assistant", "content": text},
                             {"role": "user", "content": prompts.SUBAGENT_FIX}]
                text = self._loop(ctx, messages, self.sub, 3)
                result = self._check_subagent_output(text)
            status = "ok" if result is not None else "error"
            if result is None:
                result = {"summary": "the subagent did not return valid output", "raw": text[:2000]}
        except Exception as e:  # noqa: BLE001
            log.exception("subagent %s failed", ctx.agent_id)
            result = {"summary": f"subagent failed: {type(e).__name__}: {e}"}
        out = {"ok": status == "ok", "agent_id": ctx.agent_id, "type": ctx.subagent_type, "status": status, **result}
        cur = self.store.get_run(ctx.sid, ctx.agent_id or "")
        if cur and cur["status"] == "running":  # a timed-out run keeps its timeout status
            self.store.finish_run(ctx.agent_id or "", status, out, self.clock())
        return out

    def _check_subagent_output(self, text: str) -> Optional[dict[str, Any]]:
        """The shape in plan 7, checked by code: JSON with summary/result/proposals/ids_used, and every id it
        names known to the KB (unknown ones are removed and reported)."""
        m = re.search(r"\{.*\}", text or "", re.S)
        if not m:
            return None
        try:
            d = json.loads(m.group(0))
        except json.JSONDecodeError:
            return None
        if not isinstance(d, dict) or not isinstance(d.get("summary"), str):
            return None
        out = {k: d.get(k) for k in SUBAGENT_RESULT_KEYS}
        out["proposals"] = [p for p in (d.get("proposals") or []) if isinstance(p, dict) and p.get("tool")]
        ids = [str(i) for i in (d.get("ids_used") or [])]
        known = self._ids()
        bad = [i for i in ids if known and i not in known]
        out["ids_used"] = [i for i in ids if i not in bad]
        if bad:
            out["unknown_ids_removed"] = bad
        return out

    def _ids(self) -> set[str]:
        if self._known_ids is None:
            ids: set[str] = set()
            for what, key, field_ in (("courses", "courses", "code"), ("skills", "skills", "id"),
                                      ("goals", "goals", "id")):
                env = self.gw.execute("recommendation.catalogue", {"what": what})
                for row in ((env.get("result") or {}).get(key) or []) if env.get("ok") else []:
                    ids.add(str(row.get(field_)))
            self._known_ids = ids
        return self._known_ids

    def _deliver_background(self, sid: str) -> list[str]:
        """Background subagents that finished since the last turn: shown once (decision C2)."""
        runs = self.store.undelivered_background(sid)
        self.store.mark_delivered([r["agent_id"] for r in runs])
        out = []
        for r in runs:
            res = r["result"] or {}
            out.append(f"[{r['type']} {r['agent_id']} finished: {r['status']}] {res.get('summary', '')}"
                       + (f" result: {_clip(json.dumps(res.get('result'), default=str), 1500)}"
                          if res.get("result") is not None else ""))
        return out

    # ================================================================== session summaries
    def _prepare_recurring_quiz(self, sid: str) -> None:
        """A repeating quiz starting within a day: code has its questions written ahead (no model, no card)."""
        try:
            self.actions._call(sid, "quiz.prepare_recurring", {})
        except Exception:  # noqa: BLE001  a missing question is found at the quiz itself; never break a turn
            log.exception("prepare recurring quiz failed")

    def _summarize_old_sessions(self, sid: str, current: str) -> None:
        """A session gets a short summary when the student starts a new one: written by the subagent model when one
        is configured, else the first student line (the summary is text only; nothing plans from it)."""
        for s in self.store.sessions_without_summary(sid, current):
            words = [m for m in self.store.session_messages(sid, s["session_id"], roles=("student", "assistant"))
                     if not m["text"].startswith("[card ")]
            if not words:
                continue
            summary = None
            if not self.sub.offline:
                convo = "\n".join(f"{m['role']}: {m['text'][:400]}" for m in words[:30])
                try:
                    with trace.purpose("summary"):
                        comp = self.sub.complete([{"role": "system", "content": prompts.SUMMARY_SYSTEM},
                                                  {"role": "user", "content": prompts.data_block("CHAT", convo)}], [])
                    summary = comp.text.strip()[:600] or None
                except Exception:  # noqa: BLE001  a missing summary never blocks a turn
                    summary = None
            if summary is None:
                first = next((m["text"] for m in words if m["role"] == "student"), "")
                summary = f"{len(words)} messages; started with: {first[:150]}"
            self.store.set_summary(s["session_id"], summary)


# ---------------------------------------------------------------------- helpers
def _err(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": code, "message": message}


def _clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n] + f"... [cut: {len(s) - n} more characters]"


def _for_log(res: Any) -> Any:
    """Tool results are logged whole except plans, which the recommender keeps itself."""
    if isinstance(res, dict):
        return {k: _for_log(v) for k, v in res.items() if k != "plan"}
    return res


def _assistant_message(comp: Completion) -> dict[str, Any]:
    return {"role": "assistant", "content": comp.text or None,
            "tool_calls": [{"id": c.id, "type": "function",
                            "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                           for c in comp.tool_calls]}


def _once(fn: Any) -> Any:
    """``fn`` run at most once; later calls get the first result (the guard's verdict is asked from two places)."""
    box: list[Any] = []
    lock = threading.Lock()

    def run() -> Any:
        with lock:
            if not box:
                box.append(fn())
        return box[0]
    return run
