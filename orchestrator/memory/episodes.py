"""Episode writer (main 4.7): close a stretch of conversation into one record.

Closed on a topic change, after 30 idle minutes, every 12 turns, or at session close. Ids, decisions and
outcomes are copied from the audit log by code; the LLM writes only the 80-word summary (SP-EPISODE), whose
cited turn ids must exist. On failure the episode is saved without a summary and retried overnight.
"""
from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, Callable, Optional

from orchestrator.llm.client import StructuredLLM
from orchestrator.contracts.schemas import EpisodeRecord, EpisodeSummary, LLMCallLog
from orchestrator.memory.stores import AuditLog, EpisodeStore, StateStore, TurnStore, parse_dt

IDLE_MIN = 30
MAX_TURNS = 12


class EpisodeWriter:
    def __init__(self, llm: StructuredLLM, episodes: EpisodeStore, turns: TurnStore, audit: AuditLog,
                 state: StateStore, clock: Callable):
        self.llm, self.eps, self.turns, self.audit, self.state, self.clock = llm, episodes, turns, audit, state, clock

    def should_close(self, sid: str, session_id: str, new_topic_refs: list[str]) -> Optional[str]:
        sess = self.state.load(sid)["sessions"].get(session_id) or {}
        open_turns = sess.get("episode_turns", [])
        if not open_turns:
            return None
        if len([t for t in open_turns if not t.endswith("_b")]) >= MAX_TURNS:
            return "MAX_TURNS"
        last = sess.get("last_at")
        if last and self.clock() - parse_dt(last) >= timedelta(minutes=IDLE_MIN):
            return "IDLE"
        prev = set(sess.get("episode_refs", []))
        if new_topic_refs and prev and not (set(new_topic_refs) & prev):
            return "TOPIC_CHANGE"
        return None

    def close(self, sid: str, session_id: str, reason: str = "SESSION_CLOSE") -> Optional[EpisodeRecord]:
        sess = self.state.load(sid)["sessions"].get(session_id) or {}
        tids: list[str] = sess.get("episode_turns", [])
        if not tids:
            return None
        turns = [t for t in self.turns.all(sid) if t["turn_id"] in set(tids)]
        # turns the guard flagged as injections stay out of the summary (recall feeds summaries into prompts)
        turns = [t if float((t.get("risk") or {}).get("injection") or 0) < 0.8 else
                 {**t, "text": "[message withheld]", "z1_text": "[message withheld]"} for t in turns]
        rows = [r for r in self.audit.rows(sid) if r.turn_id in set(tids)]
        st = self.state.load(sid)
        ep = EpisodeRecord(student_id=sid, session_id=session_id, start=turns[0]["at"] if turns else
                           self.clock().isoformat(), end=turns[-1]["at"] if turns else self.clock().isoformat(),
                           topic_refs=sorted(set(sess.get("episode_refs", []))),
                           decisions=[{"audit_id": r.audit_id, "command": r.command, "outcome": r.outcome}
                                      for r in rows if r.command and r.outcome in ("APPLIED", "CARD_SHOWN", "HELD")],
                           outcomes=[{"kind": "PLAN_VERSION", "id": str(r.diff.to_version)} for r in rows
                                     if r.diff and r.diff.to_version] +
                                    [{"kind": "ENTRY", "id": x} for r in rows for x in r.detail.get("entries", [])],
                           open_loops=[q["question_id"] for q in st["questions"].values() if q["status"] == "ASKED"],
                           turn_ids=tids)
        summ, _ = self.summarise(turns)
        if summ:
            ep.summary, ep.topic_hints = summ.summary, summ.topic_hints
        else:
            self.state.update(sid, lambda d: d.setdefault("episode_retry", []).append(ep.episode_id))
        ep.embedding_ref = ep.episode_id
        self.eps.save(ep)
        self.state.update(sid, lambda d: d["sessions"].setdefault(session_id, {}).update(episode_turns=[],
                                                                                         episode_refs=[]))
        return ep

    def summarise(self, turns: list[dict[str, Any]]) -> tuple[Optional[EpisodeSummary], list[LLMCallLog]]:
        ids = {t["turn_id"] for t in turns}
        if not self.llm.available:
            return self._offline_summary(turns), []

        def check(o: EpisodeSummary) -> Optional[str]:
            if [x for x in o.cited_turn_ids if x not in ids]:
                return "cited_turn_ids must be ids from TURNS"
            for sent in re.split(r"(?<=\])\s+", o.summary.strip()):
                if sent and not re.search(r"\[[^\]]+\]\s*\.?$", sent):
                    return "every sentence must end with turn ids in square brackets"
            return None

        out, log = self.llm.call("episode.summary", "SP-EPISODE", {"episode_turns": [
            {"turn_id": t["turn_id"], "role": t["role"], "text": t.get("z1_text", t["text"])} for t in turns]},
            EpisodeSummary, check=check, budgeted=False)
        return out, [log]

    @staticmethod
    def _offline_summary(turns: list[dict[str, Any]]) -> EpisodeSummary:
        """Code-only summary: the student's own sentences, cited, cut to 80 words."""
        parts, cited, words = [], [], 0
        for t in turns:
            if t["role"] != "student":
                continue
            s = t.get("z1_text", t["text"]).strip().rstrip(".?!")
            w = len(s.split()) + 4
            if words + w > 76:
                break
            parts.append(f"The student said \"{s}\" [{t['turn_id']}].")
            cited.append(t["turn_id"])
            words += w
        hints = []
        for t in turns:
            hints += re.findall(r"\b[A-Z]{2,4}\d{3}\b", t.get("z1_text", t["text"]))
        return EpisodeSummary(summary=" ".join(parts) or "The student opened the chat.", cited_turn_ids=cited,
                              topic_hints=sorted(set(hints))[:5])

    def retry_overnight(self, sid: str) -> int:
        n = 0
        for eid in list(self.state.load(sid).get("episode_retry", [])):
            ep = next((e for e in self.eps.all(sid) if e.episode_id == eid), None)
            if ep is None:  # deleted since (forgotten): nothing left to summarise
                self.state.update(sid, lambda d, x=eid: d["episode_retry"].remove(x) if x in d["episode_retry"]
                                  else None)
                continue
            turns = [t for t in self.turns.all(sid) if t["turn_id"] in set(ep.turn_ids)]
            s, _ = self.summarise(turns)
            if s:
                ep.summary, ep.topic_hints = s.summary, s.topic_hints
                self.eps.save(ep)
                self.state.update(sid, lambda d: d["episode_retry"].remove(eid))
                n += 1
        return n
