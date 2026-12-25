"""Writes go through cards (chat_agent_plan.md section 5): the model proposes, code previews and shows a card, the
student decides, code applies once and offers Undo.

Engine reads the fixed engines do not offer (current pins, current preferences) are replaced by the agent's own
record: the value it last applied through a card (``chat.action``). A value set elsewhere (the old orchestrator,
the DB viewer) is not seen; the card and the skill say so.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Callable, Optional

from . import catalog
from .clock import Clock, iso
from .gateway import Gateway, inject
from .store import ChatStore, TargetBusy, new_id

log = logging.getLogger(__name__)


class ProposalRefused(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def check_args(spec: dict[str, Any], args: dict[str, Any]) -> Optional[str]:
    """The gateway's own argument check (registry.check_args), done before a card is shown so the student is never
    asked to confirm a call the gateway would refuse."""
    params = spec.get("parameters") or {}
    props = params.get("properties") or {}
    missing = [k for k in params.get("required") or [] if args.get(k) is None]
    if missing:
        return f"missing required arguments: {missing}"
    if params.get("additionalProperties") is False:
        extra = sorted(set(args) - set(props))
        if extra:
            return f"unknown arguments {extra}; expected {sorted(props)}"
    types = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}
    for k, v in args.items():
        t = (props.get(k) or {}).get("type")
        if v is not None and isinstance(t, str) and t in types and not isinstance(v, types[t]):
            return f"argument {k!r} must be {t}"
        enum = (props.get(k) or {}).get("enum")
        if v is not None and enum and v not in enum:
            return f"argument {k!r} must be one of {enum}"
    return None


def _as_event(data: dict[str, Any], sid: str) -> dict[str, Any]:
    """The preview validates a whole event; fill what the student's real CREATE fills itself (calendar_agent
    direct_user_edit): a new id, the type's default lock and the student as source."""
    kind = data.get("type") or "MISC"
    return {**data, "type": kind, "student_id": sid, "source": "STUDENT", "created_by": "STUDENT",
            "event_id": data.get("event_id") or new_id("evt_preview"),
            "lock": data.get("lock") or ("HARD" if kind in ("MISC", "COURSE", "ACADEMIC") else "SOFT")}


class Actions:
    def __init__(self, store: ChatStore, gateway: Gateway, clock: Clock, card_ttl_days: int = 7,
                 on_applied: Optional[Callable[[str], None]] = None):
        self.store, self.gw, self.clock = store, gateway, clock
        self.ttl = timedelta(days=card_ttl_days)
        self.on_applied = on_applied or (lambda sid: None)

    # ------------------------------------------------------------------ gateway helpers
    def _call(self, sid: str, tool: str, args: dict[str, Any], student_requested: bool = False) -> dict[str, Any]:
        spec = self.gw.tool_specs().get(tool)
        if spec is None:
            return {"ok": False, "tool": tool, "error": "UNKNOWN_TOOL", "message": f"the gateway has no tool {tool}"}
        return self.gw.execute(tool, inject(spec, args, sid, iso(self.clock()), student_requested))

    def _read(self, sid: str, tool: str, args: dict[str, Any]) -> Optional[dict[str, Any]]:
        env = self._call(sid, tool, args)
        return env.get("result") if env.get("ok") else None

    # ------------------------------------------------------------------ propose
    def propose(self, sid: str, session_id: str, tool: str, model_args: dict[str, Any],
                agent_id: Optional[str] = None) -> dict[str, Any]:
        """Check, preview and store a write as a card. Raises ProposalRefused; nothing in the engines changes."""
        spec = self.gw.tool_specs().get(tool)
        if spec is None:
            raise ProposalRefused("UNKNOWN_TOOL", f"no tool {tool}")
        args = inject(spec, model_args, sid, iso(self.clock()), student_requested=True)
        bad = check_args(spec, args) or catalog.check_policy(tool, args)
        if bad:
            raise ProposalRefused("INVALID_ARGUMENTS", bad)
        before = self.read_before(sid, tool, args)
        preview = self.preview(sid, tool, args)
        if preview.get("refused"):
            raise ProposalRefused(preview.get("error") or "PREVIEW_FAILED", preview.get("message") or "")
        title, lines = catalog.describe(tool, args, before)
        lines = lines + preview.get("lines", [])
        if tool == "recommendation.update_preferences" and not (before or {}).get("known"):
            lines.append("Undo is not offered: I can't read your current preferences, only ones I set myself.")
        now = self.clock()
        row = {"action_id": new_id("act"), "session_id": session_id, "student_id": sid, "agent_id": agent_id,
               "kind": "CONFIRM", "tool": tool, "args": model_args, "target": catalog.target_of(tool, args),
               "title": title, "summary_lines": lines[:8], "status": "proposed", "before": before,
               "preview": preview.get("data"), "undo_of": None, "created_at": now, "expires_at": now + self.ttl}
        try:
            self.store.create_action(row)
        except TargetBusy as e:
            raise ProposalRefused("TARGET_BUSY", f"{e} (card {e.open_action_id}); wait for the student's answer "
                                                 "or let them decline it first") from e
        return row

    def read_before(self, sid: str, tool: str, args: dict[str, Any]) -> Any:
        """The value the write replaces, so it can be undone and shown on the card."""
        if tool == "recommendation.set_pins":
            last = self.store.last_applied(sid, tool)
            return {"pins": (last["args"] or {}).get("pins", []) if last else [], "known": bool(last)}
        if tool == "recommendation.update_preferences":
            last = self.store.last_applied(sid, tool)
            prefs = ((last or {}).get("result") or {}).get("preferences")
            return {"preferences": prefs, "known": prefs is not None}
        if tool == "recommendation.switch_goal":
            r = self._read(sid, "recommendation.get_record", {}) or {}
            refs = r.get("goals") or []
            return {"profile_ref": refs[0] if refs else None, "target_date": (r.get("goal_dates") or {}).get(refs[0]) if refs else None}
        if tool in ("recommendation.revert_plan", "recommendation.replan"):
            r = self._read(sid, "recommendation.list_plans", {}) or {}
            return {"plan_version": r.get("current_plan_version")}
        if tool == "calendar.user_edit":
            p = args.get("payload") or {}
            if p.get("event_id"):
                return self._event(sid, p["event_id"])
        if tool in ("calendar.reorder_blocks", "calendar.replace_block"):  # the tool's own dry run: new times, or a refusal
            env = self._call(sid, tool, {**{k: v for k, v in args.items() if k != "student_id"}, "dry_run": True})
            return env.get("result") if env.get("ok") else {"refused": env}
        if tool == "calendar.book_test":  # the plan's check, run now: a topic it does not allow is never carded
            env = self._call(sid, tool, {**{k: v for k, v in args.items() if k not in ("student_id",)}, "dry_run": True})
            return env.get("result") if env.get("ok") else {"refused": env}
        return None

    def _event(self, sid: str, event_id: str) -> Optional[dict[str, Any]]:
        r = self._read(sid, "calendar.query", {}) or {}
        return next((e for e in r.get("events", []) if e.get("event_id") == event_id), None)

    def preview(self, sid: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """The engine's own preview, where it has one (plan 5, step 2). A failed preview refuses the proposal."""
        if tool in ("recommendation.update_record", "recommendation.replan"):
            a = {**{k: v for k, v in args.items() if k not in ("student_id", "now")}, "dry_run": True}
            if tool == "recommendation.replan":
                a["include_plan"] = False
            env = self._call(sid, tool, a)
            if not env.get("ok"):
                return {"refused": True, "error": env.get("error"), "message": env.get("message")}
            res = env["result"]
            diff = (res.get("replan") or res).get("diff") or {}
            return {"lines": [f"Preview: {catalog.plain(x)}" for x in diff.get("explanations", [])[:4]],
                    "data": {"diff": diff}}
        if tool == "calendar.user_edit":
            p = args.get("payload") or {}
            act = str(p.get("action")).upper()
            change: dict[str, Any] = {"action": "CREATE" if act == "CREATE" else "CANCEL" if act == "CANCEL"
                                      else "UPDATE"}
            if act == "CREATE":
                change["event_data"] = _as_event(p.get("event_data") or {}, sid)
            else:
                change["event_id"] = p.get("event_id")
                patch = dict(p.get("patch") or {})
                if act == "DONE":
                    patch.pop("hours", None)
                    patch["status"] = "DONE"
                if change["action"] == "UPDATE":
                    change["patch"] = patch
            env = self._call(sid, "calendar.propose_changes", {"changes": [change], "dry_run": True})
            if not env.get("ok"):
                return {"refused": True, "error": env.get("error"), "message": env.get("message")}
            res = env["result"]
            # the calendar reports every overlap it holds; the card shows only those of the event written here
            touched = change.get("event_id") or change["event_data"]["event_id"]
            mine = [c for c in res.get("conflicts", []) if touched in (c.get("event_ids") or [])]
            lines = [f"Clash: {c.get('description')}" for c in mine[:3]]
            return {"lines": lines, "data": {"diff": res.get("diff"), "conflicts": res.get("conflicts")}}
        if tool in ("calendar.reorder_blocks", "calendar.replace_block"):
            before = self.read_before(sid, tool, args) or {}
            if before.get("refused"):
                r = before["refused"]
                return {"refused": True, "error": r.get("error"), "message": r.get("message")}
            return {"lines": [], "data": before}
        if tool == "calendar.book_test":
            before = self.read_before(sid, tool, args) or {}
            if before.get("refused"):
                r = before["refused"]
                return {"refused": True, "error": r.get("error"), "message": r.get("message")}
            # the new test has no id yet: its clashes are the ones that name it
            title = f"'{(before.get('event') or {}).get('title')}'"
            mine = [c for c in before.get("conflicts", []) if title in str(c.get("description"))]
            lines = [f"Clash: {c.get('description')}" for c in mine[:3]]
            return {"lines": lines, "data": {"event": before.get("event"), "conflicts": before.get("conflicts")}}
        if tool == "recommendation.set_pins":
            lines: list[str] = []
            data: list[Any] = []
            for pin in args.get("pins") or []:
                res = None
                for op in ("move", "add"):  # a course already in the plan moves; one not in it is added
                    res = self._read(sid, "recommendation.check_plan_rules",
                                     {"edits": [{"op": op, "code": pin.get("code"), "term": pin.get("term")}]})
                    if res is not None:
                        break
                if res is None:
                    continue
                broken = [r for r in res.get("results") or [] if r.get("outcome") == "VIOLATED"]
                data.append({"pin": pin, "feasible": res.get("feasible"),
                             "violated": [r.get("rule_id") for r in broken]})
                for r in broken[:2]:
                    w = (r.get("witnesses") or [{}])[0]
                    lines.append(f"Rule check: {catalog.plain(w.get('message') or r.get('text') or r.get('rule_id'))}")
            return {"lines": lines, "data": data}
        return {"lines": [], "data": None}

    # ------------------------------------------------------------------ decide
    def respond(self, sid: str, session_id: str, action_id: str, option: str) -> tuple[list[str], list[dict[str, Any]]]:
        """A tap on a card. -> (reply lines, new cards)."""
        a = self.store.get_action(sid, action_id)
        if a is None:
            return ["I can't find that card."], []
        now = self.clock()
        if a["status"] == "proposed" and a["expires_at"] <= now:
            self.store.decide_action(action_id, "expired", now)
            return ["That card has expired. Ask again and I'll check it against your current plan."], []
        if a["status"] != "proposed":
            return [{"applied": "That's already done.", "declined": "You already said no to that.",
                     "undone": "That was already undone.", "failed": "That one already failed; ask again.",
                     "expired": "That card has expired."}.get(a["status"], "That card is closed.")], []
        if option in ("CANCEL", "NO", "NOT_NOW") or (a["kind"] == "UNDO" and option != "UNDO"):
            if a["kind"] == "UNDO":  # dismissing the Undo chip keeps the change
                self.store.decide_action(action_id, "declined", now)
                return ["Okay, keeping it."], []
            self.store.decide_action(action_id, "declined", now)
            return ["Okay, nothing changed."], []
        if option not in ("APPLY", "UNDO"):
            return ["Okay."], []
        return self._apply(sid, session_id, a)

    def _apply(self, sid: str, session_id: str, a: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
        now = self.clock()
        if not self.store.decide_action(a["action_id"], "applied", now):  # a double tap: the first one runs it
            return ["That's already being applied."], []
        env = self._call(sid, a["tool"], a["args"], student_requested=True)
        self.store.add_message(sid, session_id, "tool", now=now, tool_name=a["tool"], tool_args=a["args"],
                               tool_ok=bool(env.get("ok")), tool_result=_trim(env))
        if not env.get("ok"):
            self.store.decide_action(a["action_id"], "failed", now, result=env, only_if="applied")
            return [f"That couldn't be applied: {env.get('message') or env.get('error')}. Nothing changed."], []
        result = env["result"]
        self.store.decide_action(a["action_id"], "applied", now, result=_trim(result), only_if="applied")
        if a["kind"] == "UNDO" and a.get("undo_of"):
            self.store.set_action_status(a["undo_of"], "undone")
        lines = result_lines(a["tool"], result, a.get("before"))
        # a new or switched goal, not the same goal with a new date (that result also says goal_set)
        if (a["tool"] == "recommendation.switch_goal" and a["kind"] == "CONFIRM" and result.get("goal_set")
                and not result.get("deadline_changed")):
            lines = self._rate_first(sid, lines)
        if a["tool"] in catalog.CALENDAR_WRITES:
            lines += self._replan_week(sid, session_id)
        self.on_applied(sid)
        cards: list[dict[str, Any]] = []
        if a["kind"] == "CONFIRM":
            undo = self.undo_call(a["tool"], a["args"], a.get("before"), result)
            if undo is not None:
                cards.append(self._undo_card(sid, session_id, a, undo))
        return (["Undone."] + lines[1:] if a["kind"] == "UNDO" else lines), cards

    def _rate_first(self, sid: str, lines: list[str]) -> list[str]:
        """A new goal's first check: what the student already knows of its skills, rated on the rating screen
        before the courses are planned, so the plan starts from where they are. Asked of the engine, never guessed;
        nothing left to rate (or the list cannot be read) keeps the usual next step."""
        r = self._read(sid, "recommendation.rating_topics", {}) or {}
        n = sum(len(s.get("topics") or []) for s in r.get("skills") or [])
        if not n:
            return lines
        skills = ", ".join(s.get("name") or s.get("skill_id") for s in r["skills"][:3])
        return lines[:1] + [f"Next step: rate what you already know of this goal's {n} topic{'s' if n != 1 else ''} "
                            f"({skills}) on the rating screen, /goals/rate. Then I can plan your courses around it."]

    def _replan_week(self, sid: str, session_id: str) -> list[str]:
        """A calendar change makes the weekly plan stale: rebuild it now (event calendar.changed), so the student is
        not asked a second time for something that always follows."""
        args = {"event": "calendar.changed", "include_plan": False}
        env = self._call(sid, "recommendation.replan", args)
        self.store.add_message(sid, session_id, "tool", now=self.clock(), tool_name="recommendation.replan",
                               tool_args=args, tool_ok=bool(env.get("ok")), tool_result=_trim(env))
        if not env.get("ok"):
            return ["Your week couldn't be re-planned just now; it will be at the next change."]
        if env["result"].get("committed") is False:  # refused by the plan checks: nothing was saved
            return ["Your study plan couldn't be rebuilt around it, so it is unchanged."]
        ex = [catalog.plain(x) for x in ((env["result"].get("diff") or {}).get("explanations") or [])[:2]]
        return ["Your week was re-planned around it." + (" " + " ".join(ex) if ex else "")]

    def undo_call(self, tool: str, args: dict[str, Any], before: Any, result: Any) -> Optional[dict[str, Any]]:
        """The call that puts the old value back (plan 5, step 5), or None when the engines offer no way back."""
        b = before if isinstance(before, dict) else {}
        if tool == "recommendation.set_pins":
            return {"tool": tool, "args": {"pins": b.get("pins", [])}}
        if tool == "recommendation.switch_goal" and b.get("profile_ref") and b.get("target_date"):  # a goal with no stored deadline cannot be put back
            stamp = self.clock().strftime("%Y%m%d%H%M%S")
            return {"tool": tool, "args": {"new_profile_ref": b["profile_ref"],
                                           "new_goal_id": f"g_{b['profile_ref']}_{stamp}",
                                           "target_date": b["target_date"]}}
        if tool == "recommendation.update_preferences" and b.get("known") and not args.get("completed_items"):
            old = b["preferences"] or {}
            u: dict[str, Any] = {"patch": {k: old.get(k) for k in (args.get("patch") or {})}}
            if args.get("reject_items"):
                u["unreject_items"] = args["reject_items"]
            if args.get("unreject_items"):
                u["reject_items"] = args["unreject_items"]
            return {"tool": tool, "args": u}
        if tool in ("recommendation.revert_plan", "recommendation.replan") and b.get("plan_version"):
            return {"tool": "recommendation.revert_plan", "args": {"to_version": int(b["plan_version"])}}
        if tool == "calendar.reorder_blocks" and b.get("before_order"):
            return {"tool": tool, "args": {"event_ids": b["before_order"]}}
        if tool == "calendar.book_test":
            eid = ((result or {}).get("data") or {}).get("event_id")
            return {"tool": "calendar.user_edit", "args": {"payload": {"action": "CANCEL", "event_id": eid}}}                 if eid else None
        if tool == "calendar.user_edit":
            p = args.get("payload") or {}
            act = str(p.get("action")).upper()
            if act == "CREATE":
                eid = ((result or {}).get("data") or {}).get("event_id")
                return {"tool": tool, "args": {"payload": {"action": "CANCEL", "event_id": eid}}} if eid else None
            if not b or act == "CANCEL":
                return None
            if act == "DONE":
                patch = {"status": "SCHEDULED", "actual_minutes": None}
            elif act == "LOCK":
                patch = {"lock": b.get("lock")}
            else:
                patch = {k: b.get(k) for k in set(p.get("patch") or {}) | {"start", "end"} if k in b}
            return {"tool": tool, "args": {"payload": {"action": "UPDATE", "event_id": p.get("event_id"),
                                                       "patch": patch}}}
        return None

    def _undo_card(self, sid: str, session_id: str, a: dict[str, Any], undo: dict[str, Any]) -> dict[str, Any]:
        now = self.clock()
        row = {"action_id": new_id("act"), "session_id": session_id, "student_id": sid, "agent_id": None,
               "kind": "UNDO", "tool": undo["tool"], "args": undo["args"], "target": a["target"],
               "title": "Undo", "summary_lines": [f"Undo: {a['title']}"], "status": "proposed", "before": None,
               "preview": None, "undo_of": a["action_id"], "created_at": now, "expires_at": now + self.ttl}
        self.store.create_action(row)
        return row


def card_json(row: dict[str, Any]) -> dict[str, Any]:
    """A chat.action row as the website's ReplyCard (chat_agent_plan.md 2.1)."""
    undo = row["kind"] == "UNDO"
    exp = row["expires_at"]
    return {"card_id": row["action_id"], "title": row["title"], "summary_lines": list(row.get("summary_lines") or []),
            "options": [{"option_id": "UNDO", "label": "Undo"}] if undo else
                       [{"option_id": "APPLY", "label": "Yes, do it"}, {"option_id": "CANCEL", "label": "Not now"}],
            "expires_at": exp.isoformat() if hasattr(exp, "isoformat") else str(exp),
            "kind": "UNDO" if undo else "CONFIRM", "label": None, "tier": "T1" if undo else "T3",
            "source": "STUDENT"}


def result_lines(tool: str, result: Any, before: Any = None) -> list[str]:
    """What really happened, read from the engine's result (never from the proposal)."""
    r = result if isinstance(result, dict) else {}
    lines = ["Done."]
    if tool == "calendar.user_edit":
        d = r.get("data") or {}
        ev = d.get("event") or {}
        verb = str(d.get("action", "")).upper()
        verb = {"CREATE": "added", "UPDATE": "changed", "MOVE": "moved", "LOCK": "locked", "DONE": "marked as done:",
                "CANCEL": "cancelled"}.get(verb, verb.lower())
        title = ev.get("title") or (before or {}).get("title") or d.get("event_id", "")
        lines = [f"Done: {verb} {title}"
                 + (f", {catalog.span(ev.get('start'), ev.get('end'))}" if ev.get("start") else "") + "."]
    elif tool == "calendar.book_test":
        ev = (r.get("data") or {}).get("event") or {}
        t = r.get("topic") or {}
        if r.get("frequency"):
            lines = [f"Done: a {r['frequency']} quiz is booked from {catalog.span(ev.get('start'), ev.get('end'))}."]
        else:
            lines = [f"Done: test on {t.get('title') or ev.get('title')} booked, "
                     f"{catalog.span(ev.get('start'), ev.get('end'))}."]
    elif tool in ("calendar.reorder_blocks", "calendar.replace_block"):
        lines = ["Done:"] + list(r.get("lines") or [])
    elif tool == "calendar.add_exam":
        ev = r.get("event") or {}
        lines = [f"Done: {ev.get('title')} is on your calendar ({catalog.when(ev.get('start'))})."]
    elif tool == "recommendation.switch_goal" and r.get("deadline_changed"):
        lines = [f"Done: {r.get('profile_ref')} now has a deadline of {_date_text(r.get('target_date'))}.",
                 "Next step: Build my week (or ask me to schedule it) to pace your study to the new date."]
    elif tool == "recommendation.switch_goal" and r.get("goal_set"):
        # the engine wrote the goal only: point at the next step instead of talking about a rebuild nobody asked for
        lines = [f"Done: your main goal is now {r.get('profile_ref')}.",
                 "Next step: want me to plan your courses around it?"]
    elif tool == "recommendation.add_short_goal" and isinstance(r.get("prep"), dict):
        # what the student asked for: the prep blocks. Plan diffs are not shown here (the course plan is not touched)
        p, what = r["prep"], f"{r['course_code']} prep" if r.get("course_code") else "Prep"
        by = _date_text(r.get("target_date")) if r.get("target_date") else "the exam"
        if p.get("blocks"):
            lines = [f"Done: {what} added for {by}: {p['blocks']} study block{'s' if p['blocks'] != 1 else ''} "
                     f"({round(p['minutes'] / 60, 1):g} h) in your plan before then, the first {catalog.when(p['first'])}."]
        else:
            lines = [f"Done: {what} added for {by}, but your week has no free slot for it yet. "
                     "Set your study windows, or ask me to schedule your week."]
        return lines
    elif tool == "recommendation.revert_plan":
        lines = [f"Done: plan version {r.get('reverted_to')} is current again (saved as version {r.get('plan_version')})."]
    rep = r.get("replan") if isinstance(r.get("replan"), dict) else (r if "diff" in r else None)
    if rep and rep.get("committed") is False:  # its differences describe a plan that was never saved
        lines.append("Your study plan couldn't be rebuilt, so it is unchanged."
                     + (" The goal itself is now switched, so the plan and the goal do not match yet."
                        if tool == "recommendation.switch_goal" else ""))
        # the reason goes in the reply, so the next turn still has it: each blocking rule and what it names
        why = "; ".join(catalog.plain(i.get("message")) for i in (rep.get("validation") or [])[:4])
        if why:
            lines.append("What blocked it: " + why)
    elif rep:
        lines += [catalog.plain(x) for x in ((rep.get("diff") or {}).get("explanations") or [])[:5]]
        if rep.get("validation_ok") is False:
            lines.append("The new plan did not pass every check: " + "; ".join(
                catalog.plain(i.get("message")) for i in (rep.get("validation") or [])[:2]))
    for u in r.get("unplaced_pins") or []:
        lines.append(f"{u.get('code')} can't be placed in {u.get('term')}: {str(u.get('reason', '')).lower().replace('_', ' ')}.")
    return lines


def _trim(v: Any, limit: int = 20000) -> Any:
    """Keep stored results small: whole plans are dropped (the plan is in the recommender's own history)."""
    if isinstance(v, dict):
        out = {k: _trim(x, limit) for k, x in v.items() if k != "plan"}
        return out
    if isinstance(v, list) and len(v) > 50:
        return [_trim(x, limit) for x in v[:50]] + [f"... {len(v) - 50} more"]
    return v


def _date_text(v: Any) -> str:
    """"Wed 20 Jan 2027" for a YYYY-MM-DD date; anything else as it is."""
    from datetime import date
    try:
        d = date.fromisoformat(str(v)[:10])
    except ValueError:
        return str(v)
    return f"{d:%a} {d.day} {d:%b %Y}"
