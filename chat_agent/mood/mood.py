"""How the student feels about a particular activity, kept so the buddy can offer help when it keeps coming up.

Read by the guard model that already judges every turn (no extra model call): it names the activity and says whether
the student stated the feeling themselves. Only explicit reports count. The student's words are not kept, only the
activity and feeling labels. A report lives 30 days. The student's mood-tracking switch (the orchestrator's
``affect_tracking``, the same one the memory panel shows) is checked when a report is recorded and when an offer is
used; off means nothing is recorded or used, and what was kept is deleted.

The rule: two explicit negative reports about the same activity in two different chats lead to one optional offer on
a card. A decline is remembered. Mood never changes mastery or the plan by itself; the offer only starts a request.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import httpx
import psycopg
from psycopg.rows import dict_row

from ..clock import Clock, iso
from ..store import new_id

if TYPE_CHECKING:
    from ..agent import ChatAgent

log = logging.getLogger(__name__)
PREFIX = "md_"                      # the id prefix of this package's cards
RETAIN = timedelta(days=30)         # a report is forgotten after this long
OFFER_TTL = timedelta(days=7)
SESSIONS_NEEDED = 2                 # distinct chats with an explicit report about the same activity
NEGATIVE = ("anxious", "frustrated", "low")
RULES = (Path(__file__).parent / "guard_rules.md").read_text(encoding="utf-8").strip()
TOOLS = {"mood_tracking": {
    "description": "Turn the student's mood tracking on or off, only when they ask (it is on by default). Off stops "
                   "recording and using how they feel about activities and deletes what was kept.",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["on"],
                   "properties": {"on": {"type": "boolean"}}}}}


def enabled() -> bool:
    return os.getenv("MOOD_TRACKING", "1").strip().lower() not in ("0", "false", "off", "no", "")


class OrchSwitch:
    """The student's switch lives in the orchestrator (memory panel); read and set it through its API."""

    def __init__(self, url: str, key: str = "", timeout_s: float = 10.0):
        self.url, self.headers = url.rstrip("/"), ({"x-api-key": key} if key else {})
        self.client = httpx.Client(timeout=timeout_s)

    def on(self, sid: str) -> bool:
        try:
            r = self.client.get(f"{self.url}/api/students/{sid}/memory", headers=self.headers)
            r.raise_for_status()
            return bool(r.json().get("affect_tracking_on", True))
        except (httpx.HTTPError, ValueError):
            return False  # when unsure, nothing is recorded or used

    def set(self, sid: str, on: bool) -> bool:
        try:
            self.client.post(f"{self.url}/api/students/{sid}/memory/action", headers=self.headers,
                             json={"session_id": "s_mood", "action": "EDIT", "target_ref": "affect_tracking",
                                   "new_value": "on" if on else "off"}).raise_for_status()
            return True
        except httpx.HTTPError:
            return False


class Mood:
    PREFIX = PREFIX
    TOOLS = TOOLS

    def __init__(self, conninfo: str, clock: Clock, switch: Any):
        self.conninfo, self.clock, self.switch = conninfo, clock, switch

    @classmethod
    def create(cls, conninfo: str, clock: Clock, orch_url: str, orch_key: str) -> Optional["Mood"]:
        return cls(conninfo, clock, OrchSwitch(orch_url, orch_key)) if enabled() else None

    def _conn(self) -> psycopg.Connection:
        return psycopg.connect(self.conninfo, autocommit=True, row_factory=dict_row)

    # ------------------------------------------------------------------ the guard call
    def guard_values(self, sid: str) -> dict[str, str]:
        """Added to the guard model's input: the rules for mood fields, and the activities already known so the same
        activity gets the same label in every chat."""
        with self._conn() as c:
            rows = c.execute("SELECT DISTINCT activity FROM mood.report WHERE student_id = %s AND at > %s LIMIT 10",
                             (sid, self.clock() - RETAIN)).fetchall()
        return {"mood_rules": RULES, "mood_data": "KNOWN_ACTIVITIES: " + str([r["activity"] for r in rows])}

    # ------------------------------------------------------------------ after the reply
    def after_turn(self, sid: str, session_id: str, turn_id: str, screened: Any, out: Any) -> Any:
        """Record what the guard read, and add an offer card to ``out`` when the rule is met. Never fails a turn."""
        try:
            risk = screened.judged.result(timeout=5)[0].risk if screened and screened.judged else None
            if risk is None or screened.stop or risk.distress == "serious" or set(risk.reasons) - {"NONE", "PII_REDACTED"}:
                return out  # a turn the guard stopped says nothing about the student's mood
            if self.record(sid, session_id, turn_id, risk) and not out.cards:
                card = self.offer(sid)
                if card:
                    out.cards.append(card)
        except Exception:  # noqa: BLE001
            log.exception("mood tracking failed; the reply goes out without it")
        return out

    def record(self, sid: str, session_id: str, turn_id: str, risk: Any) -> bool:
        """True when this turn added an explicit negative report."""
        activity = (risk.mood_about or "").strip().lower()[:60]
        if not activity or risk.feeling == "calm":
            return False  # a cue with no activity shapes the reply only; nothing is kept
        if not self.switch.on(sid):
            self.forget(sid)
            return False
        now = self.clock()
        explicit = bool(risk.mood_explicit)
        with self._conn() as c:
            c.execute("DELETE FROM mood.report WHERE student_id = %s AND at <= %s", (sid, now - RETAIN))
            c.execute("INSERT INTO mood.report (student_id, session_id, turn_id, activity, feeling, provenance, at) "
                      "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (student_id, turn_id) DO NOTHING",
                      (sid, session_id, turn_id, activity, risk.feeling, "explicit" if explicit else "inferred", now))
        return explicit and risk.feeling in NEGATIVE

    def offer(self, sid: str) -> Optional[dict[str, Any]]:
        """The one offer the rule allows now, as a card, or None. Reports older than the activity's last offer do not
        count again, and an activity the student declined is not offered again."""
        now = self.clock()
        with self._conn() as c:
            c.execute("UPDATE mood.offer SET status = 'expired', decided_at = %s WHERE student_id = %s AND "
                      "status = 'proposed' AND expires_at <= %s", (now, sid, now))
            if c.execute("SELECT 1 FROM mood.offer WHERE student_id = %s AND status = 'proposed'", (sid,)).fetchone():
                return None
            row = c.execute(
                "SELECT r.activity, count(DISTINCT r.session_id) AS n, (array_agg(r.feeling ORDER BY r.at DESC))[1] AS feeling "
                "FROM mood.report r WHERE r.student_id = %(sid)s AND r.provenance = 'explicit' AND "
                "r.feeling = ANY(%(neg)s) AND r.at > %(since)s AND r.at > coalesce((SELECT max(o.created_at) FROM "
                "mood.offer o WHERE o.student_id = r.student_id AND o.activity = r.activity), '-infinity') AND NOT EXISTS "
                "(SELECT 1 FROM mood.offer o WHERE o.student_id = r.student_id AND o.activity = r.activity AND "
                "o.status = 'declined') GROUP BY r.activity HAVING count(DISTINCT r.session_id) >= %(need)s "
                "ORDER BY n DESC, max(r.at) DESC LIMIT 1",
                {"sid": sid, "neg": list(NEGATIVE), "since": now - RETAIN, "need": SESSIONS_NEEDED}).fetchone()
            if not row:
                return None
            oid, exp = new_id("md"), now + OFFER_TTL
            c.execute("INSERT INTO mood.offer (offer_id, student_id, activity, status, created_at, expires_at) "
                      "VALUES (%s, %s, %s, 'proposed', %s, %s)", (oid, sid, row["activity"], now, exp))
        return {"card_id": PREFIX + oid, "title": f"Make {row['activity']} easier?",
                "summary_lines": [f"You've said you feel {row['feeling']} about {row['activity']} in {row['n']} different "
                                  "chats. Want me to suggest one small change?"],
                "options": [{"option_id": "APPLY", "label": "Yes, suggest one"},
                            {"option_id": "NO", "label": "No thanks"}],
                "expires_at": iso(exp), "kind": "CONFIRM", "label": None, "tier": "T0", "source": "BUDDY"}

    # ------------------------------------------------------------------ the student's answer
    def respond(self, agent: "ChatAgent", sid: str, session_id: str, card_id: str, option: str) -> dict[str, Any]:
        from ..agent import Turn
        verdict, activity = self._decide(sid, card_id[len(PREFIX):], option)
        if verdict == "accepted":  # the student's yes starts an ordinary request; the agent and its rules take over
            return agent.handle_turn(sid, session_id, f"Yes, please suggest one small change that would make {activity} "
                                                      "easier for me.")
        text = {"declined": "Okay, I won't bring that up again.", "off": "Mood tracking is off, so I dropped that.",
                "closed": "That offer is closed."}[verdict]
        with agent._student_lock(sid):
            turn_id = new_id("t")
            agent.store.add_message(sid, session_id, "student", f"[card {card_id}: {option}]", now=self.clock(),
                                    turn_id=turn_id)
            return agent._reply(sid, session_id, turn_id, Turn(text=text))

    def _decide(self, sid: str, offer_id: str, option: str) -> tuple[str, str]:
        now = self.clock()
        with self._conn() as c:
            o = c.execute("SELECT * FROM mood.offer WHERE offer_id = %s AND student_id = %s", (offer_id, sid)).fetchone()
            if not o or o["status"] != "proposed" or o["expires_at"] <= now:
                return "closed", ""
            if not self.switch.on(sid):  # checked again when used
                self.forget(sid)
                return "off", ""
            new = "accepted" if option == "APPLY" else "declined"
            hit = c.execute("UPDATE mood.offer SET status = %s, decided_at = %s WHERE offer_id = %s AND status = 'proposed'",
                            (new, now, offer_id)).rowcount
        return (new, o["activity"]) if hit else ("closed", "")

    # ------------------------------------------------------------------ switch and wipe
    def set_tracking(self, sid: str, on: bool) -> dict[str, Any]:
        if not self.switch.set(sid, on):
            return {"ok": False, "error": "SWITCH_UNREACHABLE", "message": "could not change the setting; nothing changed"}
        if not on:
            self.forget(sid)
        return {"ok": True, "mood_tracking": on}

    def forget(self, sid: str) -> None:
        with self._conn() as c, c.transaction():
            for t in ("report", "offer"):
                c.execute(f"DELETE FROM mood.{t} WHERE student_id = %s", (sid,))
