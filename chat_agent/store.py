"""The chat log in Postgres (schema ``chat``, migration 0036; chat_agent_plan.md section 6).

Rows are only added or have their status moved forward. The one delete is ``forget`` (decision C3), which erases a
student's chat log completely. Every read takes the student id and filters by it: the chat tools can never see
another student's rows.
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime
from typing import Any, Optional

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class TargetBusy(Exception):
    """A second open write on the same target (chat_agent_plan.md section 5)."""

    def __init__(self, target: str, open_action_id: Optional[str]):
        super().__init__(f"another change to {target} is waiting for the student's answer")
        self.target, self.open_action_id = target, open_action_id


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _j(v: Any) -> Any:
    return None if v is None else Jsonb(v)


class ChatStore:
    def __init__(self, conninfo: str):
        if not conninfo:
            raise RuntimeError("the chat agent needs a database: set CHAT_DATABASE_URL or DATABASE_URL")
        self.conninfo = conninfo
        self._seq_lock = threading.Lock()

    def _conn(self) -> psycopg.Connection:
        return psycopg.connect(self.conninfo, autocommit=True, row_factory=dict_row)

    def term_dates(self, terms: list[str]) -> dict[str, dict[str, str]]:
        """Key academic-calendar dates per term (kb.academic_event, term_alias like 2027-EVEN): classes start / end,
        mid-sem and end-sem windows. A term the calendar does not cover is left out."""
        kinds = {"CLASSES_START": "classes start", "CLASSES_END": "classes end", "MID_SEM_EXAM": "mid-sem exams",
                 "END_SEM_EXAM": "end-sem exams"}
        try:
            with self._conn() as c:
                rows = c.execute("SELECT term_alias, kind, min(start_date) AS s, max(end_date) AS e FROM kb.academic_event "
                                 "WHERE invalid_at IS NULL AND term_alias = ANY(%s) AND kind = ANY(%s) "
                                 "AND (audience IS NULL OR audience = 'Students') GROUP BY term_alias, kind ORDER BY s",
                                 (terms, list(kinds))).fetchall()
        except Exception:  # noqa: BLE001  no calendar table: the term rule alone
            return {}
        out: dict[str, dict[str, str]] = {}
        for r in rows:
            s, e = r["s"].strftime("%a %d %b %Y"), r["e"].strftime("%a %d %b %Y")
            out.setdefault(r["term_alias"], {})[kinds[r["kind"]]] = s if s == e else f"{s} to {e}"
        return out

    # ------------------------------------------------------------------ students and sessions
    def student_exists(self, student_id: str) -> bool:
        with self._conn() as c:
            return c.execute("SELECT 1 FROM student.student WHERE student_id = %s", (student_id,)).fetchone() is not None

    def ensure_session(self, student_id: str, session_id: str, now: datetime) -> tuple[dict[str, Any], bool]:
        """-> (session row, created now). A session id belongs to one student for good."""
        with self._conn() as c:
            row = c.execute("SELECT * FROM chat.session WHERE session_id = %s", (session_id,)).fetchone()
            if row is not None:
                if row["student_id"] != student_id:
                    raise PermissionError("this session belongs to another student")
                c.execute("UPDATE chat.session SET last_at = %s WHERE session_id = %s", (now, session_id))
                return row, False
            c.execute("INSERT INTO chat.session (session_id, student_id, started_at, last_at) VALUES (%s, %s, %s, %s)",
                      (session_id, student_id, now, now))
            return {"session_id": session_id, "student_id": student_id, "started_at": now, "last_at": now,
                    "summary": None}, True

    def sessions_without_summary(self, student_id: str, except_session: str) -> list[dict[str, Any]]:
        with self._conn() as c:
            return c.execute("SELECT * FROM chat.session WHERE student_id = %s AND summary IS NULL AND session_id <> %s "
                             "ORDER BY last_at", (student_id, except_session)).fetchall()

    def set_summary(self, session_id: str, summary: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE chat.session SET summary = %s WHERE session_id = %s", (summary, session_id))

    # ------------------------------------------------------------------ messages
    def add_message(self, student_id: str, session_id: str, role: str, text: str = "", *, now: datetime,
                    turn_id: Optional[str] = None, agent_id: Optional[str] = None, tool_name: Optional[str] = None,
                    tool_args: Any = None, tool_ok: Optional[bool] = None, tool_result: Any = None,
                    message_id: Optional[str] = None, duration_ms: Optional[int] = None) -> dict[str, Any]:
        mid = message_id or new_id("m")
        with self._seq_lock, self._conn() as c:
            seq = c.execute("SELECT coalesce(max(seq), 0) + 1 AS n FROM chat.message WHERE session_id = %s",
                            (session_id,)).fetchone()["n"]
            c.execute("INSERT INTO chat.message (message_id, session_id, student_id, seq, role, agent_id, turn_id, text, "
                      "tool_name, tool_args, tool_ok, tool_result, at, duration_ms) "
                      "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                      (mid, session_id, student_id, seq, role, agent_id, turn_id, text or "", tool_name,
                       _j(tool_args), tool_ok, _j(tool_result), now, duration_ms))
        return {"message_id": mid, "seq": seq}

    def session_messages(self, student_id: str, session_id: str, agent_id: Optional[str] = None,
                         roles: tuple[str, ...] = ("student", "assistant", "tool", "system")) -> list[dict[str, Any]]:
        with self._conn() as c:
            return c.execute(
                "SELECT * FROM chat.message WHERE student_id = %s AND session_id = %s AND role = ANY(%s) AND "
                "agent_id IS NOT DISTINCT FROM %s ORDER BY seq", (student_id, session_id, list(roles), agent_id)
            ).fetchall()

    def loaded_skills(self, student_id: str, session_id: str, agent_id: Optional[str] = None) -> list[str]:
        """Skills stay loaded for the rest of the session: read back from the load_skill calls in the log."""
        with self._conn() as c:
            rows = c.execute(
                "SELECT tool_args->>'name' AS name FROM chat.message WHERE student_id = %s AND session_id = %s AND "
                "role = 'tool' AND tool_name = 'load_skill' AND tool_ok AND agent_id IS NOT DISTINCT FROM %s "
                "ORDER BY seq", (student_id, session_id, agent_id)).fetchall()
        return list(dict.fromkeys(r["name"] for r in rows if r["name"]))

    def turns(self, student_id: str, limit: int, before: Optional[str]) -> tuple[list[dict[str, Any]], bool]:
        """The website's transcript: the student's and the main agent's words, newest ``limit`` before ``before``
        (a message id), returned oldest first."""
        with self._conn() as c:
            cut = None
            if before:
                cut = c.execute("SELECT at, seq FROM chat.message WHERE message_id = %s AND student_id = %s",
                                (before, student_id)).fetchone()
            q = ("SELECT message_id, session_id, turn_id, role, text, at, seq FROM chat.message WHERE student_id = %s AND "
                 "role IN ('student', 'assistant') AND agent_id IS NULL AND text <> ''")
            params: list[Any] = [student_id]
            if cut:
                q += " AND (at, seq) < (%s, %s)"
                params += [cut["at"], cut["seq"]]
            q += " ORDER BY at DESC, seq DESC LIMIT %s"
            params.append(limit + 1)
            rows = c.execute(q, params).fetchall()
            more = len(rows) > limit
            rows = list(reversed(rows[:limit]))
            cards = self._turn_cards(c, student_id, [r["turn_id"] for r in rows if r["role"] == "assistant"])
        for r in rows:
            r["cards"] = cards.get((r["session_id"], r["turn_id"]), []) if r["role"] == "assistant" else []
        return rows, more

    def _turn_cards(self, c: psycopg.Connection, student_id: str, turn_ids: list[str]
                    ) -> dict[tuple[str, str], list[dict[str, Any]]]:
        """(session, turn) -> the cards that turn's reply showed. chat.action has no turn_id, so the message log links
        them: a proposed card's id is in the turn's tool row; an Undo card belongs to the turn of the first tap that
        applied the card it undoes (a later double tap shows nothing)."""
        rows = c.execute(
            "SELECT * FROM (SELECT DISTINCT ON (l.action_id) l.session_id AS shown_session, l.turn_id AS shown_turn, "
            "l.seq AS shown_seq, a.* FROM ("
            "  SELECT session_id, turn_id, seq, at, tool_result->>'card_id' AS action_id FROM chat.message "
            "  WHERE student_id = %(sid)s AND role = 'tool' AND agent_id IS NULL AND tool_result->>'card_id' IS NOT NULL"
            "  UNION ALL "
            "  SELECT m.session_id, m.turn_id, m.seq, m.at, u.action_id FROM chat.action u JOIN chat.message m "
            "  ON m.student_id = u.student_id AND m.role = 'student' AND "
            "     m.text IN ('[card ' || u.undo_of || ': APPLY]', '[card ' || u.undo_of || ': UNDO]') "
            "  WHERE u.student_id = %(sid)s AND u.kind = 'UNDO'"
            ") l JOIN chat.action a ON a.action_id = l.action_id AND a.student_id = %(sid)s "
            "ORDER BY l.action_id, l.at, l.seq) x WHERE shown_turn = ANY(%(turns)s) ORDER BY shown_seq, created_at",
            {"sid": student_id, "turns": turn_ids}).fetchall()
        out: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault((r["shown_session"], r["shown_turn"]), []).append(r)
        return out

    # ------------------------------------------------------------------ chat-history tools (section 6.2)
    def search(self, student_id: str, query: str, frm: Optional[str] = None, to: Optional[str] = None,
               role: Optional[str] = None, limit: int = 10) -> list[dict[str, Any]]:
        conds = ["student_id = %s", "role IN ('student', 'assistant')", "agent_id IS NULL"]
        params: list[Any] = [student_id]
        if frm:
            conds.append("at >= %s")
            params.append(frm)
        if to:
            conds.append("at <= %s")
            params.append(to)
        if role in ("student", "assistant"):
            conds.append("role = %s")
            params.append(role)
        where = " AND ".join(conds)
        with self._conn() as c:
            rows = c.execute(
                f"SELECT session_id, seq, at, role, text, ts_rank(tsv, websearch_to_tsquery('english', %s)) AS rank "
                f"FROM chat.message WHERE {where} AND tsv @@ websearch_to_tsquery('english', %s) "
                f"ORDER BY rank DESC, at DESC LIMIT %s", [query] + params + [query, limit]).fetchall()
            if not rows:  # course codes and ids ("CHE331", "sk_dsa") are not English words: plain substring match
                rows = c.execute(f"SELECT session_id, seq, at, role, text FROM chat.message WHERE {where} AND "
                                 f"text ILIKE %s ORDER BY at DESC LIMIT %s",
                                 params + [f"%{query}%", limit]).fetchall()
        return [{"session_id": r["session_id"], "seq": r["seq"], "at": r["at"].isoformat(), "role": r["role"],
                 "quote": _quote(r["text"], query)} for r in rows]

    def around(self, student_id: str, session_id: str, around_seq: int, before: int = 5, after: int = 5
               ) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT seq, at, role, text, tool_name FROM chat.message WHERE student_id = %s AND session_id = %s AND "
                "agent_id IS NULL AND role IN ('student', 'assistant') AND seq BETWEEN %s AND %s ORDER BY seq",
                (student_id, session_id, around_seq - 4 * before, around_seq + 4 * after)).fetchall()
        # tool rows sit between the words, so the window is widened above and cut back to the words here
        lo = [r for r in rows if r["seq"] < around_seq][-before:]
        hi = [r for r in rows if r["seq"] >= around_seq][:after + 1]
        return [{"seq": r["seq"], "at": r["at"].isoformat(), "role": r["role"], "text": r["text"]} for r in lo + hi]

    def sessions(self, student_id: str, frm: Optional[str] = None, to: Optional[str] = None, limit: int = 20
                 ) -> list[dict[str, Any]]:
        conds, params = ["student_id = %s"], [student_id]
        if frm:
            conds.append("last_at >= %s")
            params.append(frm)
        if to:
            conds.append("started_at <= %s")
            params.append(to)
        with self._conn() as c:
            rows = c.execute(f"SELECT session_id, started_at, last_at, summary FROM chat.session WHERE "
                             f"{' AND '.join(conds)} ORDER BY last_at DESC LIMIT %s", params + [limit]).fetchall()
        return [{"session_id": r["session_id"], "started_at": r["started_at"].isoformat(),
                 "last_at": r["last_at"].isoformat(), "summary": r["summary"]} for r in rows]

    def changes(self, student_id: str, frm: Optional[str] = None, to: Optional[str] = None,
                target: Optional[str] = None, limit: int = 30) -> list[dict[str, Any]]:
        conds = ["student_id = %s", "status IN ('applied', 'declined', 'undone', 'failed')"]
        params: list[Any] = [student_id]
        if frm:
            conds.append("created_at >= %s")
            params.append(frm)
        if to:
            conds.append("created_at <= %s")
            params.append(to)
        if target:
            conds.append("target LIKE %s")
            params.append(target + "%")
        with self._conn() as c:
            rows = c.execute(f"SELECT action_id, session_id, kind, tool, args, target, status, before, result, "
                             f"created_at, decided_at FROM chat.action WHERE {' AND '.join(conds)} "
                             f"ORDER BY created_at DESC LIMIT %s", params + [limit]).fetchall()
        out = []
        for r in rows:
            out.append({"action_id": r["action_id"], "session_id": r["session_id"], "kind": r["kind"],
                        "tool": r["tool"], "args": r["args"], "target": r["target"], "status": r["status"],
                        "before": r["before"], "after": _short(r["result"]),
                        "proposed_at": r["created_at"].isoformat(),
                        "decided_at": r["decided_at"].isoformat() if r["decided_at"] else None})
        return out

    # ------------------------------------------------------------------ actions (cards)
    def create_action(self, row: dict[str, Any]) -> dict[str, Any]:
        cols = ("action_id", "session_id", "student_id", "agent_id", "kind", "tool", "args", "target", "title",
                "summary_lines", "status", "before", "preview", "undo_of", "created_at", "expires_at")
        vals = [row.get(k) for k in cols]
        for i, k in enumerate(cols):
            if k in ("args", "summary_lines", "before", "preview"):
                vals[i] = _j(vals[i])
        with self._conn() as c:
            try:
                c.execute(f"INSERT INTO chat.action ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", vals)
            except psycopg.errors.UniqueViolation as e:
                if "chat_action_one_open_per_target" not in str(e):
                    raise
                other = c.execute("SELECT action_id FROM chat.action WHERE student_id = %s AND target = %s AND "
                                  "status = 'proposed' AND kind = 'CONFIRM'",
                                  (row["student_id"], row["target"])).fetchone()
                raise TargetBusy(row["target"], other and other["action_id"]) from e
        return row

    def get_action(self, student_id: str, action_id: str) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            return c.execute("SELECT * FROM chat.action WHERE action_id = %s AND student_id = %s",
                             (action_id, student_id)).fetchone()

    def decide_action(self, action_id: str, status: str, now: datetime, result: Any = None,
                      only_if: str = "proposed") -> bool:
        """Move a card on from ``only_if``; False when someone else already did (a double tap)."""
        with self._conn() as c:
            cur = c.execute("UPDATE chat.action SET status = %s, decided_at = %s, result = coalesce(%s, result) "
                            "WHERE action_id = %s AND status = %s", (status, now, _j(result), action_id, only_if))
            return cur.rowcount == 1

    def set_action_status(self, action_id: str, status: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE chat.action SET status = %s WHERE action_id = %s", (status, action_id))

    def open_actions(self, student_id: str, now: datetime) -> list[dict[str, Any]]:
        with self._conn() as c:
            c.execute("UPDATE chat.action SET status = 'expired', decided_at = %s WHERE student_id = %s AND "
                      "status = 'proposed' AND expires_at <= %s", (now, student_id, now))
            return c.execute("SELECT action_id, kind, tool, title, target, created_at FROM chat.action WHERE "
                             "student_id = %s AND status = 'proposed' ORDER BY created_at", (student_id,)).fetchall()

    def last_applied(self, student_id: str, tool: str) -> Optional[dict[str, Any]]:
        """The newest applied write of ``tool`` (its args are the value the agent last set)."""
        with self._conn() as c:
            return c.execute("SELECT * FROM chat.action WHERE student_id = %s AND tool = %s AND status = 'applied' "
                             "ORDER BY decided_at DESC LIMIT 1", (student_id, tool)).fetchone()

    # ------------------------------------------------------------------ subagent runs
    def create_run(self, row: dict[str, Any]) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO chat.agent_run (agent_id, session_id, student_id, type, task, inputs, background, "
                      "status, started_at) VALUES (%s, %s, %s, %s, %s, %s, %s, 'running', %s)",
                      (row["agent_id"], row["session_id"], row["student_id"], row["type"], row["task"],
                       Jsonb(row.get("inputs") or {}), bool(row.get("background")), row["started_at"]))

    def finish_run(self, agent_id: str, status: str, result: Any, now: datetime) -> None:
        with self._conn() as c:
            c.execute("UPDATE chat.agent_run SET status = %s, result = %s, finished_at = %s WHERE agent_id = %s",
                      (status, _j(result), now, agent_id))

    def get_run(self, student_id: str, agent_id: str) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            return c.execute("SELECT * FROM chat.agent_run WHERE agent_id = %s AND student_id = %s",
                             (agent_id, student_id)).fetchone()

    def runs(self, student_id: str, status: Optional[str] = None) -> list[dict[str, Any]]:
        with self._conn() as c:
            if status:
                return c.execute("SELECT * FROM chat.agent_run WHERE student_id = %s AND status = %s "
                                 "ORDER BY started_at", (student_id, status)).fetchall()
            return c.execute("SELECT * FROM chat.agent_run WHERE student_id = %s ORDER BY started_at",
                             (student_id,)).fetchall()

    def undelivered_background(self, student_id: str) -> list[dict[str, Any]]:
        with self._conn() as c:
            return c.execute("SELECT * FROM chat.agent_run WHERE student_id = %s AND background AND NOT delivered AND "
                             "status <> 'running' ORDER BY finished_at", (student_id,)).fetchall()

    def mark_delivered(self, agent_ids: list[str]) -> None:
        if not agent_ids:
            return
        with self._conn() as c:
            c.execute("UPDATE chat.agent_run SET delivered = true WHERE agent_id = ANY(%s)", (agent_ids,))

    # ------------------------------------------------------------------ forget (decision C3)
    def forget(self, student_id: str) -> dict[str, int]:
        """Erase the student's whole chat log: actions, subagent runs, messages, sessions. Engine data stays."""
        out: dict[str, int] = {}
        with self._conn() as c, c.transaction():
            # undo_of references another action; clear it before deleting the rows it points at
            c.execute("UPDATE chat.action SET undo_of = NULL WHERE student_id = %s", (student_id,))
            for t in ("action", "agent_run", "trace", "message", "session"):
                out[t] = c.execute(f"DELETE FROM chat.{t} WHERE student_id = %s", (student_id,)).rowcount
        return out


def _quote(text: str, query: str, width: int = 200) -> str:
    low, words = text.lower(), [w for w in query.lower().split() if len(w) > 2] or [query.lower()]
    pos = min((p for p in (low.find(w) for w in words) if p >= 0), default=0)
    start = max(0, pos - width // 3)
    s = text[start:start + width].strip()
    return ("..." if start > 0 else "") + s + ("..." if start + width < len(text) else "")


def _short(v: Any, n: int = 1500) -> Any:
    if v is None:
        return None
    s = json.dumps(v, default=str)
    return v if len(s) <= n else s[:n] + "..."
