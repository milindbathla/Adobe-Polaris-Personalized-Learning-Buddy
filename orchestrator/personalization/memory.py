"""What the student told the buddy, kept in mem0: the personalization agent's memory.

Why mem0: its search is what our own was not. It ranks a memory by meaning (the embedding) and by the exact words
(BM25 over the stored text) together, so "my football day" finds "I have football practice on Friday evenings" and an
exact course code still wins. Our own store scored words and vectors separately and missed matches like that.

How it is wired:
- Every model call goes through LiteLLM (PS section 5). mem0 has no LiteLLM embedder, and its LiteLLM chat class
  sends no key or endpoint, so both go through the buddy's own client (`StructuredLLM`): the same keys, routes,
  timeouts and logs as every other call.
- The vectors live in our Postgres (pgvector, collection `orchestrator_memory`), so the store is the one database.
  With no database (the offline tests, a JSON dev setup) they go to a local Qdrant folder under the data dir.
- mem0 telemetry is off before mem0 is imported: no PostHog events and no remote notice fetch. The change history
  mem0 keeps is in memory only; our audit log is the record of every write.
- One mem0 memory is one fact. Its metadata carries what the kernel needs: kind, family, status, quote, the turns it
  came from, the persona entry it backs, valid_from and invalid_at. A replaced fact is marked, never rewritten
  (bi-temporal rule); only forgetting deletes.

The kernel and the old agent call it with the interface the old SemanticStore had (add, search, invalidate, ...), so
nothing above it changed.
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

import psycopg
from typing import Any, Callable, Iterable, Optional

os.environ.setdefault("MEM0_TELEMETRY", "False")  # before mem0 is imported: telemetry is read at import time

import mem0.utils.spacy_models as _spacy  # noqa: E402
from mem0 import Memory  # noqa: E402
from mem0.configs.base import MemoryConfig  # noqa: E402
from mem0.embeddings.base import EmbeddingBase  # noqa: E402
from mem0.llms.base import LLMBase  # noqa: E402

from orchestrator.contracts.schemas import CapabilityToken, SemanticFact, now_iso  # noqa: E402
from orchestrator.memory.stores import (KIND_FAMILY, Capabilities, PersonaWriteError,  # noqa: E402
                                        looks_imperative)

log = logging.getLogger(__name__)
# mem0 downloads a spaCy model when spaCy is installed without it; nothing may be fetched at runtime (PS section 5).
# With no local model, mem0 searches without lemmas and entities.
_spacy._ensure_model_available = lambda: None
COLLECTION = "orchestrator_memory"
_META = ("kind", "quote", "source_turn_ids", "persona_entry_id", "valid_from", "invalid_at", "status", "source_rank")


class MemoryUnavailable(RuntimeError):
    pass


class _Embedder(EmbeddingBase):
    """mem0's embedder, sent through the buddy's LiteLLM client."""

    def __init__(self, embed: Callable[[list[str]], Optional[list[list[float]]]]):
        super().__init__()
        self._embed = embed

    def embed(self, text: str, memory_action: Any = None) -> list[float]:
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: list[str], memory_action: Any = "add") -> list[list[float]]:
        v = self._embed(list(texts))
        if not v:
            raise MemoryUnavailable("memory needs an embedding model: set EMBEDDING_MODEL")
        return v


class _Chat(LLMBase):
    """mem0's chat model, sent through the buddy's LiteLLM client. Used only if mem0 is asked to infer facts."""

    def __init__(self, llm: Any):
        self.llm = llm

    def generate_response(self, messages: list[dict[str, str]], response_format: Any = None, tools: Any = None,
                          tool_choice: str = "auto") -> str:
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        user = "\n".join(m["content"] for m in messages if m["role"] != "system")
        text, _, _ = self.llm.backend.complete("memory.mem0", system, user, None, 0.0)
        return text


class StudentMemory:
    """mem0 for one process. Built on first use: the embedding size is read from the model then."""

    def __init__(self, caps: Capabilities, llm: Any, embed: Callable[[list[str]], Optional[list[list[float]]]],
                 data_dir: Path, database_url: "Optional[str | Callable[[], str]]" = None):
        self.caps, self.llm, self._embed, self.data_dir, self.db = caps, llm, embed, Path(data_dir), database_url
        self._m: Optional[Memory] = None
        self._lock = threading.Lock()

    # -------------------------------------------------- mem0
    @property
    def mem(self) -> Memory:
        with self._lock:
            if self._m is None:
                self._m = self._build()
            return self._m

    def _build(self) -> Memory:
        emb = _Embedder(self._embed)
        dims = len(emb.embed("dimension probe"))
        if self.db:
            url = self.db() if callable(self.db) else self.db
            with psycopg.connect(url) as c:
                if not c.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone():
                    raise MemoryUnavailable("memory needs the pgvector extension: use the pgvector/pgvector:0.8.0-pg16 "
                                            "image (docker-compose.yml) and run the migrations")
            # mem0 creates its table in the first schema on the path: ours, schema orchestrator (CLAUDE.md section 3)
            url += ("&" if "?" in url else "?") + "options=-csearch_path%3Dorchestrator,public"
            store = {"provider": "pgvector", "config": {"collection_name": COLLECTION, "embedding_model_dims": dims,
                                                         "connection_string": url}}
        else:
            store = {"provider": "qdrant", "config": {"collection_name": COLLECTION, "embedding_model_dims": dims,
                                                       "path": str(self.data_dir / "mem0"), "on_disk": True}}
        # the embedder and chat entries only get mem0 through its config checks; both are replaced right after
        cfg = MemoryConfig(vector_store=store, history_db_path=":memory:",
                           llm={"provider": "litellm", "config": {"model": "unused"}},
                           embedder={"provider": "openai", "config": {"api_key": "unused", "embedding_dims": dims}})
        m = Memory(cfg)
        m.embedding_model, m.llm = emb, _Chat(self.llm)
        return m

    @staticmethod
    def _fact(sid: str, r: dict[str, Any]) -> SemanticFact:
        md = r.get("metadata") or {}
        return SemanticFact(fact_id=r["id"], student_id=sid, text=r["memory"],
                            **{k: md[k] for k in _META if md.get(k) is not None})

    def _rows(self, sid: str, **filters: Any) -> list[dict[str, Any]]:
        return self.mem.get_all(filters={"user_id": sid, **filters}, top_k=1000).get("results") or []

    # -------------------------------------------------- read (sync)
    def all(self, sid: str) -> list[SemanticFact]:
        return sorted((self._fact(sid, r) for r in self._rows(sid)), key=lambda f: f.valid_from)

    def valid(self, sid: str) -> list[SemanticFact]:
        return [f for f in self.all(sid) if f.status == "ACTIVE" and f.invalid_at is None]

    def search(self, sid: str, text: str, k: int = 5, family: Optional[str] = None, min_score: float = 0.05
               ) -> list[tuple[SemanticFact, float]]:
        """mem0's hybrid search, scoped to one student and to facts still valid."""
        if not (text or "").strip():
            return []
        filters: dict[str, Any] = {"user_id": sid, "status": "ACTIVE"}
        if family:
            filters["family"] = family
        rows = self.mem.search(text, filters=filters, top_k=k, threshold=min_score).get("results") or []
        return [(self._fact(sid, r), round(float(r.get("score") or 0.0), 4)) for r in rows]

    # -------------------------------------------------- write
    def add(self, token: CapabilityToken, fact: SemanticFact) -> SemanticFact:
        self.caps.check(token, "semantic.write", fact.student_id)
        if looks_imperative(fact.text, fact.quote):
            # recall feeds these facts into prompts, so an instruction stored here would be replayed to the model
            raise PersonaWriteError("IMPERATIVE_TEXT", "fact text looks like an instruction to the system")
        md = {k: v for k, v in fact.model_dump(mode="json").items() if k in _META and v is not None}
        md["family"] = KIND_FAMILY.get(fact.kind, "about")
        r = self.mem.add([{"role": "user", "content": fact.text}], user_id=fact.student_id, infer=False, metadata=md)
        return fact.model_copy(update={"fact_id": r["results"][0]["id"], "embedding": None})

    def _mark(self, mid: str, **md: Any) -> None:
        self.mem.update(mid, metadata=md)

    def invalidate(self, token: CapabilityToken, sid: str, fact_id: str, status: str = "SUPERSEDED") -> bool:
        """RETRACTED is forgetting: the fact is deleted. Any other status keeps it, marked invalid."""
        self.caps.check(token, "semantic.write", sid)
        hit = next((f for f in self.valid(sid) if f.fact_id == fact_id), None)
        if hit is None and status != "RETRACTED":
            return False
        if status == "RETRACTED":
            try:
                self.mem.delete(fact_id)
            except ValueError:
                return False
            return True
        self._mark(fact_id, status=status, invalid_at=now_iso())
        return True

    def invalidate_for_entry(self, token: CapabilityToken, sid: str, entry_ids: Iterable[str],
                             status: str = "RETRACTED") -> int:
        ids = set(entry_ids)
        return sum(self.invalidate(token, sid, f.fact_id, status) for f in self.valid(sid)
                   if f.persona_entry_id in ids)

    def restore(self, token: CapabilityToken, sid: str, fact_id: str) -> bool:
        """Undo a SUPERSEDED mark (the newer fact that replaced it was rejected)."""
        self.caps.check(token, "semantic.write", sid)
        if not any(f.fact_id == fact_id and f.status == "SUPERSEDED" for f in self.all(sid)):
            return False
        self._mark(fact_id, status="ACTIVE", invalid_at=None)
        return True

    def link_entry(self, sid: str, fact_id: str, entry_id: str) -> None:
        self._mark(fact_id, persona_entry_id=entry_id)

    def wipe(self, sid: str) -> int:
        n = len(self._rows(sid))
        if n:
            self.mem.delete_all(user_id=sid)
        return n
