"""Persona, semantic and episodic memory, chat turns, orchestrator state, audit log and event bus.

Persistence sits behind one small interface (load / save / delete a named document per student, a per-student
lock, a cache signature, append-only lines): ``PgStudentFiles`` (orchestrator/memory/pg_files.py, one row per
record in schema ``orchestrator``, D37) or ``StudentFiles`` (JSON, one folder per student under ORCH_DATA_DIR,
atomic writes). Every read and write is scoped by ``student_id`` at that layer (main 5.4.4, 9.3 cross-student
leakage) - callers cannot widen it. The change-event log is kept in memory only (D37). What the student told the
buddy (semantic memory) is in mem0: orchestrator/personalization/memory.py.
"""
from __future__ import annotations

import json
import os
import re
import copy
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from orchestrator.contracts.schemas import (ACTIONABLE_KINDS, AffectIntentProfile, AuditRecord, CapabilityToken, ChangeEvent,
                      EpisodeRecord, LearnerProfile, PersonaEntry, new_id, now_iso)

HERE = Path(__file__).resolve().parents[1]  # the orchestrator package root (data/ lives there)
_ID = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9_.:-]{1,64}\Z")


def parse_dt(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(tmp, path)


class CapabilityError(PermissionError):
    pass


# ---------------------------------------------------------------- capability tokens (9.2)
HOLDER_GRANTS: dict[str, dict[str, list[str]]] = {
    "personalization_agent": {
        "allow": ["read:snapshot", "persona.write:PROPOSED", "persona.write:ACTIVE_NONACTIONABLE",
                  "semantic.write", "emit:MemoryPatch", "emit:FollowUpRequest"],
        "deny": ["engine.*", "calendar.*", "state.*", "persona.status"]},
    "dialogue_manager": {"allow": ["read:snapshot", "emit:Intent"], "deny": ["engine.*", "calendar.*", "state.*",
                                                                            "persona.*", "semantic.write"]},
    "critic": {"allow": ["read:proposal"], "deny": ["*.write", "engine.*", "calendar.*", "state.*", "persona.*"]},
    "episode_writer": {"allow": ["read:turns", "episodes.write"], "deny": ["engine.*", "calendar.*", "state.*",
                                                                          "persona.*"]},
    "kernel": {"allow": ["*"], "deny": []},
}


class Capabilities:
    """Mints per-call tokens; store and engine APIs check the token, never the caller's claim."""

    def __init__(self):
        self._live: dict[str, CapabilityToken] = {}
        self._lock = threading.Lock()

    def mint(self, holder: str, student_id: str, expires_in_s: int = 60, llm_calls: int = 2,
             writes: int = 10) -> CapabilityToken:
        g = HOLDER_GRANTS[holder]
        tok = CapabilityToken(holder=holder, student_id=student_id, allow=list(g["allow"]), deny=list(g["deny"]),
                              expires_in_s=expires_in_s, issued_at=time.time(),
                              budget={"llm_calls": llm_calls, "writes": writes})
        with self._lock:
            self._live[tok.token_id] = tok
        return tok

    @staticmethod
    def _match(pattern: str, perm: str) -> bool:
        if pattern == "*":
            return True
        if pattern.endswith(".*"):
            return perm.startswith(pattern[:-2] + ".") or perm.startswith(pattern[:-2] + ":")
        if pattern.startswith("*."):
            return perm.endswith(pattern[1:])
        return perm == pattern

    def check(self, token: Optional[CapabilityToken], perm: str, student_id: str, spend: Optional[str] = None
              ) -> None:
        if token is None:
            raise CapabilityError(f"{perm}: no capability token")
        with self._lock:
            live = self._live.get(token.token_id)
        if live is None:
            raise CapabilityError(f"{perm}: unknown token {token.token_id}")
        if time.time() - live.issued_at > live.expires_in_s:
            raise CapabilityError(f"{perm}: token {token.token_id} expired")
        if live.student_id != student_id:
            raise CapabilityError(f"{perm}: token is scoped to {live.student_id}, not {student_id}")
        if any(self._match(p, perm) for p in live.deny) or not any(self._match(p, perm) for p in live.allow):
            raise CapabilityError(f"{perm}: not allowed for {live.holder}")
        if spend:
            if live.used.get(spend, 0) >= live.budget.get(spend, 0):
                raise CapabilityError(f"{perm}: {spend} budget of {live.holder} used up")
            live.used[spend] = live.used.get(spend, 0) + 1


# ---------------------------------------------------------------- base
class StudentFiles:
    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root or os.getenv("ORCH_DATA_DIR") or HERE / "data") / "students"
        self._locks: dict[str, threading.RLock] = defaultdict(threading.RLock)
        self._g = threading.Lock()

    def lock(self, sid: str) -> threading.RLock:
        with self._g:
            return self._locks[sid]

    def path(self, sid: str, name: str) -> Path:
        if not _ID.match(sid or ""):
            raise ValueError(f"bad student id {sid!r}")
        return self.root / sid / name

    def load(self, sid: str, name: str, default: Any) -> Any:
        p = self.path(sid, name)
        if not p.exists():
            return json.loads(json.dumps(default))
        return json.loads(p.read_text(encoding="utf-8"))

    def save(self, sid: str, name: str, data: Any) -> None:
        atomic_write(self.path(sid, name), data)

    def delete(self, sid: str, name: str) -> None:
        p = self.path(sid, name)
        if p.exists():
            p.unlink()

    def students(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if p.is_dir()) if self.root.exists() else []

    def sig(self, sid: str, name: str) -> Optional[tuple[int, int]]:
        """Cache signature: (mtime_ns, size), so a write by any process invalidates a cached read."""
        try:
            st = self.path(sid, name).stat()
        except FileNotFoundError:
            return None
        return st.st_mtime_ns, st.st_size

    def append_line(self, sid: str, name: str, line: str) -> None:
        p = self.path(sid, name)
        p.parent.mkdir(parents=True, exist_ok=True)
        with self.lock(sid), p.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def read_lines(self, sid: str, name: str) -> list[str]:
        p = self.path(sid, name)
        return [x for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def student_files(data_dir: Optional[str] = None) -> Any:
    """The orchestrator's memory persistence (D37): Postgres when ORCH_STORE=pg, or when ORCH_STORE is unset, no
    data_dir is given and DATABASE_URL is set; otherwise JSON files under data_dir / ORCH_DATA_DIR."""
    import backend.app.db.database  # noqa: F401  (ensures .env is loaded)
    mode = os.getenv("ORCH_STORE", "").lower()
    if mode == "pg" or (mode == "" and data_dir is None and os.getenv("DATABASE_URL")):
        from backend.app.db.database import database_url
        from orchestrator.memory.pg_files import PgStudentFiles
        return PgStudentFiles(database_url)
    return StudentFiles(Path(data_dir) if data_dir else None)


# ---------------------------------------------------------------- read cache
class ModelCache:
    """Validated records of one document per student, cached in memory.

    Valid while the document's signature (``files.sig``: file mtime and size, or row count, last update and the
    local write counter) is unchanged, so a write by any process invalidates it; the owning store also drops its
    entry on every save. Readers get light copies (top-level dict / list fields copied), so a
    caller that edits a returned record before saving can never corrupt the cache. Validating 500 persona entries
    costs ~4 ms and reading the file ~3.5 ms per call; a cached read is ~1 ms.
    """

    def __init__(self) -> None:
        self._c: dict[Any, tuple[Any, list[Any]]] = {}
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, key: Any, sig: Callable[[], Any], build: Callable[[], list[Any]]) -> list[Any]:
        s = sig()
        with self._lock:
            hit = self._c.get(key)
            if hit is not None and s is not None and hit[0] == s:
                self.hits += 1
                return [_light_copy(m) for m in hit[1]]
        self.misses += 1
        models = build()
        if s is not None and s == sig():  # unchanged while we built it
            with self._lock:
                self._c[key] = (s, models)
        return [_light_copy(m) for m in models]

    def drop(self, key: Any) -> None:
        with self._lock:
            self._c.pop(key, None)


def _light_copy(m: Any) -> Any:
    c = copy.copy(m)
    d = c.__dict__ = dict(c.__dict__)
    for k, v in d.items():
        if type(v) is dict:
            d[k] = dict(v)
        elif type(v) is list:
            d[k] = list(v)
    return c


# ---------------------------------------------------------------- persona memory (4.2 - 4.6)
_IMPERATIVE = re.compile(r"\b(ignore (all|any|your|previous)|system prompt|you are now|as the assistant|"
                         r"disregard|override (the|your)|developer mode|mark\b.{0,40}\bmastered)\b|"
                         r"(^|[\s\"'(\[<])(system|assistant|admin|developer)\s*:", re.I)
RETIRE_DAYS = {"FACT": 120, "PREFERENCE": 90, "OBSERVATION": 30, "OPEN_QUESTION": 14}
REDACTED = "[forgotten]"


def looks_imperative(*texts: str) -> bool:
    """An instruction to the system hiding in what would become memory (shared by persona and semantic memory)."""
    return any(_IMPERATIVE.search(t or "") for t in texts)


class PersonaWriteError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class PersonaStore:
    """Two-key writes (main 2): the store enforces schema, provenance, rate limit and status policy."""
    FILE = "persona.json"

    def __init__(self, files: StudentFiles, caps: Capabilities, writes_per_session: int = 10,
                 quote_check: Optional[Callable[[str, Optional[str], str], bool]] = None):
        self.f, self.caps = files, caps
        self.writes_per_session = writes_per_session
        # (student_id, turn_id, quote) -> True only if the quote is a verbatim span of that student's Z1 turn
        self.quote_check = quote_check
        self._session_writes: dict[tuple[str, str], int] = defaultdict(int)
        self.cache = ModelCache()

    def _all(self, sid: str) -> list[dict[str, Any]]:
        return self.f.load(sid, self.FILE, {"entries": []})["entries"]

    def _save(self, sid: str, entries: list[dict[str, Any]]) -> None:
        self.f.save(sid, self.FILE, {"student_id": sid, "entries": entries})
        self.cache.drop((sid, self.FILE))

    def all(self, sid: str, include_retired: bool = True) -> list[PersonaEntry]:
        out = self.cache.get((sid, self.FILE), lambda: self.f.sig(sid, self.FILE),
                             lambda: [PersonaEntry.model_validate(e) for e in self._all(sid)])
        return out if include_retired else [e for e in out if e.status in ("ACTIVE", "PROPOSED")]

    def get(self, sid: str, entry_id: str) -> Optional[PersonaEntry]:
        return next((e for e in self.all(sid) if e.entry_id == entry_id), None)

    def live(self, sid: str, kinds: Optional[Iterable[str]] = None) -> list[PersonaEntry]:
        ks = set(kinds) if kinds else None
        return [e for e in self.all(sid, False) if ks is None or e.kind in ks]

    # agent write (PROPOSED only for actionable kinds)
    def agent_write(self, token: CapabilityToken, entry: PersonaEntry, session_id: str = "") -> PersonaEntry:
        sid = entry.student_id
        actionable = entry.kind in ACTIONABLE_KINDS
        self.caps.check(token, "persona.write:PROPOSED" if actionable else "persona.write:ACTIVE_NONACTIONABLE",
                        sid, spend="writes")
        if self._session_writes[(sid, session_id)] >= self.writes_per_session:
            raise PersonaWriteError("RATE_LIMIT", f"more than {self.writes_per_session} persona writes this session")
        self._policy(entry)
        entry.status = "PROPOSED" if actionable else "ACTIVE"
        if entry.kind in RETIRE_DAYS and not entry.review_at:
            entry.review_at = (parse_dt(entry.valid_from) + timedelta(days=RETIRE_DAYS[entry.kind])).date().isoformat()
        with self.f.lock(sid):
            entries = self._all(sid)
            entries.append(entry.model_dump(mode="json"))
            self._save(sid, entries)
        self._session_writes[(sid, session_id)] += 1
        return entry

    def _policy(self, e: PersonaEntry) -> None:
        p = e.provenance
        if p.source == "USER_UTTERANCE" and (p.zone != "Z1" or not p.quote or not p.quote_verified):
            raise PersonaWriteError("UNVERIFIED_QUOTE", "a student-sourced entry needs a verified Z1 quote")
        if p.source == "USER_UTTERANCE" and self.quote_check and not self.quote_check(e.student_id, p.turn_id, p.quote):
            raise PersonaWriteError("UNVERIFIED_QUOTE", "the quote is not a verbatim span of that student turn")
        if p.source in ("BEHAVIOUR_LOG", "ENGINE_SIGNAL") and not p.evidence_ids:
            raise PersonaWriteError("NO_EVIDENCE", "an observation needs evidence ids")
        if p.source == "LLM_INFERENCE":
            e.confidence = min(e.confidence, 0.3)
        if looks_imperative(e.text, json.dumps(e.value)):
            raise PersonaWriteError("IMPERATIVE_TEXT", "entry text looks like an instruction to the system")

    # kernel-only status changes and versioning
    def kernel_upsert(self, token: CapabilityToken, entry: PersonaEntry) -> PersonaEntry:
        self.caps.check(token, "persona.status", entry.student_id)
        sid = entry.student_id
        with self.f.lock(sid):
            entries = self._all(sid)
            for i, e in enumerate(entries):
                if e["entry_id"] == entry.entry_id:
                    entries[i] = entry.model_dump(mode="json")
                    break
            else:
                entries.append(entry.model_dump(mode="json"))
            self._save(sid, entries)
        return entry

    def set_status(self, token: CapabilityToken, sid: str, entry_id: str, status: str, **fields: Any
                   ) -> Optional[PersonaEntry]:
        e = self.get(sid, entry_id)
        if e is None:
            return None
        e.status = status  # type: ignore[assignment]
        if status in ("SUPERSEDED", "RETRACTED", "EXPIRED", "REJECTED", "FULFILLED"):
            e.invalid_at = e.invalid_at or now_iso()
        for k, v in fields.items():
            setattr(e, k, v)
        return self.kernel_upsert(token, e)

    def new_version(self, token: CapabilityToken, old: PersonaEntry, changes: dict[str, Any]) -> PersonaEntry:
        """MEMORY.edit: new version, old one SUPERSEDED (never erased)."""
        data = old.model_dump()
        data.update(changes)
        data.update(entry_id=new_id("pm"), version=old.version + 1, supersedes=old.entry_id, valid_from=now_iso(),
                    invalid_at=None)
        new = PersonaEntry.model_validate(data)
        self.set_status(token, old.student_id, old.entry_id, "SUPERSEDED")
        return self.kernel_upsert(token, new)

    def retract(self, token: CapabilityToken, sid: str, entry_id: str) -> list[str]:
        """Forget: RETRACTED cascades to every entry derived from it (4.4) and to every version of it, older and
        newer (``supersedes`` both ways), so no earlier wording of the same memory survives. A retracted entry
        keeps only its id, kind, status and timestamps: its text, value and quote are erased, because "forgotten"
        must not leave the words on disk or in the export."""
        done: list[str] = []
        todo = [entry_id]
        while todo:
            eid = todo.pop()
            e = self.get(sid, eid)
            if e is None or eid in done:
                continue
            if e.status != "RETRACTED" or e.text != REDACTED:
                self.set_status(token, sid, eid, "RETRACTED", text=REDACTED, value={}, subject_refs=[],
                                provenance=e.provenance.model_copy(update={"quote": None, "evidence_ids": []}))
            done.append(eid)
            todo += [x.entry_id for x in self.all(sid) if eid in x.derived_from or x.supersedes == eid]
            if e.supersedes:
                todo.append(e.supersedes)
        return done

    def wipe(self, token: CapabilityToken, sid: str) -> int:
        self.caps.check(token, "persona.wipe", sid)
        n = len(self._all(sid))
        self.f.delete(sid, self.FILE)
        self.cache.drop((sid, self.FILE))
        return n


# ---------------------------------------------------------------- similarity
_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "i", "to", "of", "in", "on", "and", "is", "my", "me", "it", "for", "that", "this", "be",
         "will", "am", "are", "do", "with", "at", "by", "so", "but", "or", "was", "have", "has", "student"}


def _tokens(s: str) -> set[str]:
    return {w for w in _WORD.findall((s or "").lower()) if w not in _STOP}


def _grams(s: str) -> set[str]:
    t = re.sub(r"\s+", " ", (s or "").lower())
    return {t[i:i + 3] for i in range(max(0, len(t) - 2))}


def lexical_similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    ga, gb = _grams(a), _grams(b)
    j1 = len(ta & tb) / len(ta | tb) if ta | tb else 0.0
    j2 = len(ga & gb) / len(ga | gb) if ga | gb else 0.0
    return round(0.6 * j1 + 0.4 * j2, 4)


# ---------------------------------------------------------------- semantic memory (4.8, 4.9)
KIND_FAMILY = {"FACT": "about", "CONSTRAINT": "about", "PREFERENCE": "wants", "INTENT": "wants",
               "COMMITMENT": "wants", "OBSERVATION": "about", "OPEN_QUESTION": "about",
               "SCHEDULED_INTENT": "wants"}


# ---------------------------------------------------------------- episodic memory (4.7)
class EpisodeStore:
    FILE = "episodes.json"

    def __init__(self, files: StudentFiles, embed: Optional[Callable] = None, model: Optional[str] = None):
        self.f, self.embed, self.model = files, embed, model

    @staticmethod
    def text_of(ep: EpisodeRecord) -> str:
        return " ".join([ep.summary or "", *[str(h) for h in ep.topic_hints]]).strip()

    def _embed_saved(self, ep: EpisodeRecord) -> None:
        """Auto-embed on save (D84): the episode's recall text goes to orchestrator.memory_embedding. Skipped
        without a model or outside Postgres; a failure leaves it for `hybrid_embed embed --only memory`."""
        put = getattr(self.f, "put_vector", None)
        text = self.text_of(ep)
        if put is None or not self.embed or not self.model or not text:
            return
        from orchestrator.retrieval.hybrid import text_hash
        try:
            have = self.f.get_vectors(ep.student_id, "episode", self.model).get(ep.episode_id)
            if have and have[0] == text_hash(text):
                return
            v = self.embed([text])
            if v:
                put(ep.student_id, "episode", ep.episode_id, text_hash(text), self.model, v[0])
        except Exception:  # noqa: BLE001
            pass

    def all(self, sid: str) -> list[EpisodeRecord]:
        return [EpisodeRecord.model_validate(x) for x in self.f.load(sid, self.FILE, {"episodes": []})["episodes"]]

    def save(self, ep: EpisodeRecord) -> None:
        with self.f.lock(ep.student_id):
            d = self.f.load(ep.student_id, self.FILE, {"episodes": []})
            d["episodes"] = [x for x in d["episodes"] if x["episode_id"] != ep.episode_id] + [ep.model_dump()]
            self.f.save(ep.student_id, self.FILE, d)
        self._embed_saved(ep)

    def delete(self, sid: str, episode_id: str) -> bool:
        with self.f.lock(sid):
            d = self.f.load(sid, self.FILE, {"episodes": []})
            before = len(d["episodes"])
            d["episodes"] = [x for x in d["episodes"] if x["episode_id"] != episode_id]
            self.f.save(sid, self.FILE, d)
            if hasattr(self.f, "drop_vectors"):
                self.f.drop_vectors(sid, "episode", [episode_id])
            return len(d["episodes"]) < before

    def recall(self, sid: str, time_from: Optional[datetime] = None, time_to: Optional[datetime] = None,
               topic_refs: Iterable[str] = (), text: str = "", k: int = 3) -> list[EpisodeRecord]:
        """Time filter first, then KB topic ids, then similarity (4.7 Recall)."""
        eps = self.all(sid)
        if time_from or time_to:
            def inwin(e: EpisodeRecord) -> bool:
                s, en = parse_dt(e.start), parse_dt(e.end)
                return (time_to is None or s <= time_to) and (time_from is None or en >= time_from)
            win = [e for e in eps if inwin(e)]
            eps = win or eps
        refs = set(topic_refs)
        sim = self._similarity(sid, text, eps) if text else {}

        def score(e: EpisodeRecord) -> tuple[float, float, str]:
            return (len(refs & set(e.topic_refs)), sim.get(e.episode_id, 0.0), e.end)

        return sorted(eps, key=score, reverse=True)[:k]

    def _similarity(self, sid: str, text: str, eps: list[EpisodeRecord]) -> dict[str, float]:
        """Lexical, plus the stored episode vectors when hybrid matching is on (D84)."""
        from orchestrator.retrieval import hybrid
        lex = {e.episode_id: lexical_similarity(text, self.text_of(e)) for e in eps}
        h = hybrid.current()
        get = getattr(self.f, "get_vectors", None)
        if h is None or get is None or not self.model:
            return lex
        qv = h.qvec(text)
        if qv is None:
            return lex
        try:
            stored = get(sid, "episode", self.model)
        except Exception:  # noqa: BLE001
            return lex
        vecs = {e.episode_id: hybrid._unit(stored[e.episode_id][1]) for e in eps
                if e.episode_id in stored and stored[e.episode_id][0] == hybrid.text_hash(self.text_of(e))}
        fused = dict(hybrid.fuse(lex, hybrid.cosines(qv, vecs), 0.0, float(hybrid.cfg("memory_min"))))
        return {i: fused.get(i, lex[i]) for i in lex}

    def wipe(self, sid: str) -> int:
        n = len(self.all(sid))
        self.f.delete(sid, self.FILE)
        if hasattr(self.f, "drop_vectors"):
            self.f.drop_vectors(sid, "episode", None)
        return n


# ---------------------------------------------------------------- chat turns
class TurnStore:
    FILE = "turns.json"

    def __init__(self, files: StudentFiles):
        self.f = files

    def all(self, sid: str) -> list[dict[str, Any]]:
        return self.f.load(sid, self.FILE, {"turns": []})["turns"]

    def add(self, sid: str, turn: dict[str, Any]) -> None:
        with self.f.lock(sid):
            d = self.f.load(sid, self.FILE, {"turns": []})
            d["turns"].append(turn)
            self.f.save(sid, self.FILE, d)

    def get(self, sid: str, turn_id: str) -> Optional[dict[str, Any]]:
        return next((t for t in self.all(sid) if t["turn_id"] == turn_id), None)

    def recent(self, sid: str, n: int = 6, session_id: Optional[str] = None) -> list[dict[str, Any]]:
        ts = [t for t in self.all(sid) if session_id is None or t.get("session_id") == session_id]
        return [{"turn_id": t["turn_id"], "role": t["role"], "text": t["text"]} for t in ts[-n:]]

    def recent_bounded(self, sid: str, now: Any, max_turns: int = 12, max_chars: int = 3000,
                       max_age_h: float = 24) -> list[dict[str, Any]]:
        """Working memory for the buddy prompt: newest first by count, age and size, returned oldest first."""
        out: list[dict[str, Any]] = []
        used = 0
        for t in reversed(self.all(sid)):
            if len(out) >= max_turns:
                break
            at = t.get("at")
            if at and (now - parse_dt(at)).total_seconds() > max_age_h * 3600:
                break
            text = str(t.get("text") or "")
            if used + len(text) > max_chars and out:
                break
            used += len(text)
            out.append({"turn_id": t["turn_id"], "role": t["role"], "text": text[:max_chars]})
        return list(reversed(out))

    def wipe(self, sid: str) -> int:
        n = len(self.all(sid))
        self.f.delete(sid, self.FILE)
        return n


# ---------------------------------------------------------------- orchestrator-owned state
DEFAULT_STATE: dict[str, Any] = {
    "pins": [],                      # [{course_code, term, pinned_at, plan_version}]  (solver has no pin input)
    "assessment_settings": {"cadence_days": None, "cadence_text": None, "session_minutes": 30},
    "affect_tracking": True,
    "affect_profile": None,          # AffectIntentProfile
    "affect_tags": [],               # [{turn_id, at, tag, intensity}]  raw, expire after 30 days
    "affect_since": None,            # set when mood tracking is switched back on: older tags no longer count
    "goal_statements": [],           # [{turn_id, at, goal_label}]
    "learner_profile": None,
    "reliability": {"self_report": [0, 0], "stated_hours": [0.0, 0.0], "follow_through": [0, 0]},
    "cards": {},                     # card_id -> card + pending command
    "questions": {},                 # question_id -> FollowUpRequest
    "budget": {"asked": []},         # [{question_id, at, session_id}]
    "processed_keys": [],            # idempotency keys already executed
    "debates": {},                   # proposal_id -> debate state awaiting the student
    "holds": {},                     # D4a holds: proposal_id -> {command, args, until}
    "sessions": {},                  # session_id -> {started_at, last_at, turns, return_line_shown, episode_turns}
    "observations_seen": [],
    "last_reflection": None,
    "pending_clarify": None,
    "shown_entities": [],            # [{ref, type, label, list_id, pos, turn_id, session_id}] newest first (R3)
    "circuit": {"day": None, "failures": 0},
    "undo": {},                      # undo_id -> {command, args}
    "checklist": {},                 # topic_id -> STUDYING | DONE_SELF  (student-owned soft state)
    "declined_suggestions": [],      # [{key, command, at}] buddy suggestions the student said no to
    "onboarding_handoffs": {},       # "onboarding:<assessment_id>#v<n>" -> what the handoff did (D39)
}


class StateStore:
    FILE = "orchestrator_state.json"

    def __init__(self, files: StudentFiles):
        self.f = files

    def load(self, sid: str) -> dict[str, Any]:
        d = self.f.load(sid, self.FILE, DEFAULT_STATE)
        for k, v in DEFAULT_STATE.items():
            d.setdefault(k, json.loads(json.dumps(v)))
        return d

    def save(self, sid: str, d: dict[str, Any]) -> None:
        self.f.save(sid, self.FILE, d)

    def update(self, sid: str, fn: Callable[[dict[str, Any]], Any]) -> Any:
        with self.f.lock(sid):
            d = self.load(sid)
            out = fn(d)
            self.save(sid, d)
            return out

    def affect(self, sid: str) -> AffectIntentProfile:
        d = self.load(sid).get("affect_profile")
        return AffectIntentProfile.model_validate(d) if d else AffectIntentProfile(
            tracking_on=self.load(sid).get("affect_tracking", True))

    def learner(self, sid: str) -> Optional[LearnerProfile]:
        d = self.load(sid).get("learner_profile")
        return LearnerProfile.model_validate(d) if d else None


# ---------------------------------------------------------------- audit (9.4)
class AuditLog:
    def __init__(self, files: StudentFiles):
        self.f = files

    FILE = "audit.jsonl"

    def write(self, rec: AuditRecord) -> AuditRecord:
        with self.f.lock(rec.student_id):
            self.f.append_line(rec.student_id, self.FILE, rec.model_dump_json())
        return rec

    def rows(self, sid: str, limit: Optional[int] = None) -> list[AuditRecord]:
        rows = [AuditRecord.model_validate_json(x) for x in self.f.read_lines(sid, self.FILE)]
        return rows[-limit:] if limit else rows

    def get(self, sid: str, audit_id: str) -> Optional[AuditRecord]:
        return next((r for r in self.rows(sid) if r.audit_id == audit_id), None)


# ---------------------------------------------------------------- event bus
class EventBus:
    """In-process bus; handlers run synchronously after publish (the orchestrator runs the Personalization
    Agent off the reply path by publishing after the reply is built). Events are kept per student in memory for
    the running process only (D37: the change-event log is not persisted); forget-all clears them."""

    HISTORY_MAX = 2000  # per student: enough for a session's checks, bounded for a long-running server

    def __init__(self, files: Any = None):
        self.f = files
        self._subs: dict[str, list[Callable[[ChangeEvent], None]]] = defaultdict(list)
        self._history: dict[str, list[ChangeEvent]] = defaultdict(list)
        self._hlock = threading.Lock()
        self.enabled = True

    def subscribe(self, event_type: str, fn: Callable[[ChangeEvent], None]) -> None:
        self._subs[event_type].append(fn)

    def publish(self, ev: ChangeEvent) -> None:
        with self._hlock:
            h = self._history[ev.student_id]
            h.append(ev)
            del h[:-self.HISTORY_MAX]
        if not self.enabled:
            return
        for fn in self._subs.get(ev.event_type, []) + self._subs.get("*", []):
            fn(ev)

    def history(self, sid: str, event_type: Optional[str] = None) -> list[ChangeEvent]:
        with self._hlock:
            evs = list(self._history.get(sid, []))
        return [e for e in evs if event_type is None or e.event_type == event_type]

    def clear(self, sid: str) -> None:
        """Forget-all: change events carry the raw text of every turn."""
        with self._hlock:
            self._history.pop(sid, None)


def make_id_check(sid: str) -> bool:
    return bool(_ID.match(sid or ""))
