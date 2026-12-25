"""The retrieval service the kernel calls for read-only questions (build plan R2, R3, RC, R6).

    answer(ctx, question, ask_type, mentions, subject_texts, interests, rule_topic) -> RetrievalResult

1. ask_type: the caller's (the model chooses it), else DESCRIBE.
2. Entities: references the LLM picked from SHOWN_ENTITIES (validated against the index), then the student's words
   through resolve_entity.
   A close race becomes ``ambiguous`` and the kernel asks with one-tap options.
3. The plan table (config/retrieval_plans.yaml) says which tools to run per entity type.
4. Results are cached on (plan, entities, args, KB version, student state); a rebuild of the index bumps the KB
   version, any change to the student's context changes the key, so a cached answer is never staler than the data.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import socket
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional, Sequence
from urllib.parse import urlsplit

import yaml

from orchestrator.kernel import turn_log

from . import config
from .db import KBReader, RetrievalUnavailable, reader_from_env
from .models import Candidate, FactCard, Resolution, RetrievalResult, StudentContext
from .resolve import resolve_entity
from .tools import TOOLS, Runtime, ToolOut, tool_purpose

log = logging.getLogger(__name__)
PLANS_FILE = Path(__file__).resolve().parents[2] / "config" / "retrieval_plans.yaml"
REMAP = {("REQUIRES", "course"): "ELIGIBILITY", ("GAP", "course"): "ELIGIBILITY", ("PATH", "course"): "ELIGIBILITY",
         ("RESOURCES", "course"): "TEACHES", ("WHO_TEACHES", "course"): "TEACHES", ("WHEN", "career"): "CAREER_INFO",
         ("TEACHES", "career"): "CAREER_INFO", ("TEACHES", "role_track"): "ROLE_INFO", ("TEACHES", "skill"): "WHO_TEACHES",
         ("TEACHES", "topic"): "WHERE_TAUGHT", ("ELIGIBILITY", "career"): "GAP", ("ELIGIBILITY", "goal"): "GAP"}
CODE_IN = re.compile(r"\b[A-Z]{2,5}\s?\d{3}[A-Z]?\b")

def norm_words(s: str) -> str:
    return " ".join(re.findall(r"[a-z]+", (s or "").lower()))


def _load_plans() -> dict[str, Any]:
    plans = yaml.safe_load(PLANS_FILE.read_text(encoding="utf-8"))
    check_plans(plans)
    return plans


def check_plans(plans: dict[str, Any]) -> None:
    """Every tool the plan table names exists and documents what it answers and which ask_types it serves
    (docstring "Plans:"). A tool added to the table without that is refused at start-up, not found by a student."""
    from .tools import tool_plans, tool_purpose
    bad: list[str] = []
    for at, plan in plans.items():
        for names in (plan.get("tools") or {}).values():
            for n in names:
                if n not in TOOLS:
                    bad.append(f"{at}: unknown tool {n!r}")
                elif not tool_purpose(n):
                    bad.append(f"{at}: tool {n!r} has no docstring")
                elif at not in tool_plans(n):
                    bad.append(f"{at}: tool {n!r} does not list {at} under 'Plans:' in its docstring")
    if bad:
        raise ValueError(f"{PLANS_FILE.name}: " + "; ".join(bad))


class _Breaker:
    """Embeddings are optional: after a failure the embedder is skipped for a while instead of stalling turns."""

    def __init__(self, fn: Callable[[list[str]], list[list[float]]], cool_s: float = 300):
        self.fn, self.cool_s, self.until = fn, cool_s, 0.0

    def __call__(self, texts: list[str]) -> list[list[float]]:
        if time.time() < self.until:
            raise RuntimeError("embedder cooling down after a failure")
        try:
            return self.fn(texts)
        except Exception:
            self.until = time.time() + self.cool_s
            raise


def _reachable(url: str, timeout: float = 0.3) -> bool:
    try:
        p = urlsplit(url)
        with socket.create_connection((p.hostname or "localhost", p.port or 80), timeout=timeout):
            return True
    except OSError:
        return False


def embedder_from_env() -> tuple[Optional[Callable[[list[str]], list[list[float]]]], Optional[str]]:
    """The query-side embedder (same model and prefixes as the index, D24), or (None, None) when unavailable."""
    try:
        from backend.app.ingest.careers import embedding_model, litellm_embedder
        model = embedding_model()
        if model.startswith("ollama/") and not _reachable(os.getenv("EMBEDDING_API_BASE") or "http://localhost:11434"):
            return None, None
        return _Breaker(litellm_embedder(model, "query")), model
    except Exception as e:  # noqa: BLE001  no litellm / no config: lexical only
        log.info("retrieval embeddings off: %s", type(e).__name__)
        return None, None


class Retrieval:
    def __init__(self, reader: KBReader, kb: Any = None, embedder: Any = None, model: Optional[str] = None):
        self.reader, self.kb, self.embedder, self.model = reader, kb, embedder, model
        self.plans = _load_plans()
        self._cache: dict[str, tuple[float, RetrievalResult]] = {}
        self._kb_version: tuple[float, str] = (0.0, "")
        self._lock = threading.Lock()
        self.last_trace: Optional[dict[str, Any]] = None  # the last fused search's trace (D110), for the debug view

    @classmethod
    def from_env(cls, kb: Any = None, embeddings: bool = True) -> "Retrieval":
        reader = reader_from_env()
        reader.conn()  # fail now (RetrievalUnavailable) rather than on the first question
        emb, model = embedder_from_env() if embeddings else (None, None)
        return cls(reader, kb, emb, model)

    def _dept_names(self) -> set[str]:
        """Field names of the programmes ("chemical engineering", "computer science and engineering"), lower-cased,
        read once from kb.programme. Empty when it cannot be read."""
        if getattr(self, "_depts", None) is None:
            try:
                rows, _ = self.reader.rows("SELECT name FROM kb.programme WHERE invalid_at IS NULL", cap=200)
                self._depts = {norm_words(re.sub(r"^.*?\bin\s+", "", r["name"])) for r in rows if r.get("name")}
            except Exception:  # noqa: BLE001  not readable: no department words are dropped
                self._depts = set()
        return self._depts

    # -------------------------------------------------- versions and cache (R6)
    def kb_version(self) -> str:
        now = time.time()
        if now - self._kb_version[0] > 30:
            rows, _ = self.reader.rows("SELECT coalesce(max(built_at)::text, '') AS v, count(*) AS n "
                                       "FROM kb.entity_search")
            self._kb_version = (now, f"{rows[0]['v']}:{rows[0]['n']}")
        return self._kb_version[1]

    def _key(self, *parts: Any) -> str:
        return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()

    # -------------------------------------------------- entities
    def resolve(self, text: str, types: Optional[Sequence[str]] = None, *, ctx: Optional[StudentContext] = None,
                type_priority: Sequence[str] = ()) -> Resolution:
        res = resolve_entity(self.reader, text, types, type_priority=type_priority or (types or ()),
                             prefer_refs=ctx.prefer_refs() if ctx else (), prefer_dept=ctx.dept if ctx else None,
                             embedder=self.embedder, model=self.model)
        turn_log.event(f'Retrieval: resolve "{text}" as {list(types or [])} -> {res.decision}',
                       {"entity": res.entity.model_dump(mode="json") if res.entity else None,
                        "candidates": [{"ref": c.entity_ref, "type": c.entity_type, "label": c.label,
                                        "score": c.score, "method": c.method} for c in (res.candidates or [])][:8]})
        return res

    def _lookup_refs(self, refs: list[str], types: Sequence[str]) -> dict[str, Candidate]:
        if not refs:
            return {}
        rows, _ = self.reader.rows("SELECT entity_ref, entity_type, label, detail FROM kb.entity_search "
                                   "WHERE entity_ref = ANY(%s)", (refs,))
        return {r["entity_ref"]: Candidate(entity_ref=r["entity_ref"], entity_type=r["entity_type"], label=r["label"],
                                           score=1.0, method="reference", detail=r["detail"] or {})
                for r in rows if not types or r["entity_type"] in types}

    # -------------------------------------------------- the question
    def answer(self, ctx: StudentContext, question: str, *, ask_type: Optional[str] = None,
               mentions: Sequence[dict[str, Any]] = (), subject_texts: Sequence[str] = (),
               interests: Sequence[str] = (), now: Optional[datetime] = None,
               standalone: Optional[str] = None, turn_text: Optional[str] = None,
               rule_topic: Optional[str] = None, department: Optional[str] = None,
               topic: Optional[str] = None, parity: Optional[str] = None,
               kind: Optional[str] = None, explain: bool = False, provider: Optional[str] = None,
               video: bool = False, scope: Optional[str] = None) -> RetrievalResult:
        turn_log.event("Retrieval: question in", {"question": question, "standalone": standalone,
                                                  "ask_type_asked": ask_type, "mentions": list(mentions),
                                                  "subject_texts": list(subject_texts)})
        r = self._answer(ctx, question, ask_type=ask_type, mentions=mentions, subject_texts=subject_texts,
                         interests=interests, now=now, standalone=standalone, turn_text=turn_text, rule_topic=rule_topic,
                         department=department, topic=topic, parity=parity, kind=kind,
                         explain=explain, provider=provider, video=video, scope=scope)
        turn_log.event(f"Retrieval: result (plan {r.plan_id}, {len(r.cards)} cards"
                       + (f", empty: {r.empty_reason}" if r.empty_reason else "") + ")",
                       {"lead": r.lead, "empty_text": r.empty_text, "tool_calls": r.tool_calls,
                        "ambiguous": [c.label for c in r.ambiguous.candidates] if r.ambiguous else None,
                        "cards": [{"type": c.entity_type, "ref": c.entity_ref,
                                   "fields": {k: v for k, v in c.fields.items() if k in (
                                       "title", "code", "course", "course_title", "lecture_title", "skill", "topic",
                                       "goal", "score", "via", "why", "snippet", "evidence")}}
                                  for c in r.cards[:10]]})
        return r

    def _answer(self, ctx: StudentContext, question: str, *, ask_type: Optional[str] = None,
                mentions: Sequence[dict[str, Any]] = (), subject_texts: Sequence[str] = (),
                interests: Sequence[str] = (), now: Optional[datetime] = None,
                standalone: Optional[str] = None, turn_text: Optional[str] = None,
               rule_topic: Optional[str] = None, department: Optional[str] = None,
               topic: Optional[str] = None, parity: Optional[str] = None,
               kind: Optional[str] = None, explain: bool = False, provider: Optional[str] = None,
               video: bool = False, scope: Optional[str] = None) -> RetrievalResult:
        q = standalone or question
        at = ask_type if ask_type in self.plans else "DESCRIBE"
        plan = self.plans.get(at)
        if plan is None:
            return RetrievalResult(plan_id="none", ask_type=at, empty_reason="OUT_OF_SCOPE")
        types: list[str] = list(plan.get("types") or [])
        args: dict[str, Any] = {"question": q, "window_days": config.get("opportunities.window_days")}
        if rule_topic:  # the model's choice from RULE_TOPICS: its curated rules lead
            args["rule_topic"] = rule_topic
        if department:  # FACULTY: the unit code or exact unit name the model chose
            args["department"] = department
        if topic:  # FACULTY: the research keywords the model chose
            args["topic"] = topic
        if turn_text:  # the student's own message: material search embeds it (prefetched by the kernel, D110)
            args["turn_text"] = turn_text
        if parity:  # the model's choice for "next semester": ODD or EVEN
            args["parity"] = parity
        if kind:  # the model's choice: hackathon, competition, internship, club or project
            args["kind"] = kind
        for k, v in (("explain", explain), ("provider", provider), ("video", video), ("scope", scope)):
            if v:  # the model's flags: the student wants an explanation / a provider / videos / a time window
                args[k] = v
        if at == "EXPLORE":
            got = [t for t in interests if t and t.strip()]
            from_memory = False
            if not got and ctx.interests:
                got, from_memory = list(ctx.interests[:5]), True
            args["interests"] = got
            args["from_memory"] = from_memory

        entities: list[Candidate] = []
        ambiguous: Optional[Resolution] = None
        searched: list[str] = []
        refs = [m["ref"] for m in mentions if m.get("ref") and m.get("confidence") == "HIGH"]
        # course codes the student typed decide which course is meant: a model-supplied reference to another course
        # is dropped ("prerequisites does CHE413 have" came back as MTH741, review 3 Q39)
        typed = {c.replace(" ", "").upper() for c in CODE_IN.findall(q)}
        if typed:
            refs = [r for r in refs if not r.startswith("course:") or r.split(":", 1)[1].upper() in typed]
        if refs and (types or at in ("REMAINING", "RULE")):  # "how many credits does it have?" read as REMAINING
            # a confident, valid reference the chosen plan does not cover ("what do I need before taking it?" read as
            # REQUIRES while "it" is a course): keep the entity, switch to the plan that fits its type
            any_type = self._lookup_refs(refs, [])
            first = next((any_type[r] for r in refs if r in any_type), None)
            if first is not None and (not types or first.entity_type not in types):
                at = REMAP.get((at, first.entity_type), "DESCRIBE")
                plan = self.plans[at]
                types = list(plan.get("types") or [])
        if types:
            known = self._lookup_refs(refs, types)
            entities += [known[r] for r in refs if r in known]
            texts = [m["text"] for m in mentions if m.get("text") and not (m.get("ref") in known)]
            texts += [t for t in subject_texts if t]
            if "course" in types:
                texts = sorted(typed) + texts  # a typed code is always a subject of its own
            if len(texts) > 1:
                # "machine learning courses in chemical engineering": the department is where, not what. As a subject
                # it fuzzy-matched a course objective sentence and the answer led with it (D117)
                depts = self._dept_names()
                subj = [t for t in texts if norm_words(t) not in depts]
                texts = subj or texts
            seen: set[str] = set()
            for t in texts:
                k = t.strip().lower()
                if not k or k in seen:
                    continue
                seen.add(k)
                searched.append(t)
                res = self.resolve(t, types, ctx=ctx, type_priority=types)
                if res.decision == "RESOLVED" and res.entity and res.entity.entity_ref not in {e.entity_ref for e in entities}:
                    entities.append(res.entity)
                elif res.decision == "AMBIGUOUS" and ambiguous is None:
                    ambiguous = res
            if not entities and ambiguous is None and searched and at != "DESCRIBE":
                # the words name something this question type does not cover ("tell me about the quant track"
                # read as TEACHES): describe it instead of saying nothing was found
                alt = list(self.plans["DESCRIBE"]["types"])
                for t in searched:
                    res = self.resolve(t, alt, ctx=ctx, type_priority=alt)
                    if res.decision == "RESOLVED" and res.entity and res.entity.entity_type not in types:
                        at, plan, types = "DESCRIBE", self.plans["DESCRIBE"], alt
                        entities.append(res.entity)
                        break
            if typed:  # only the courses the student typed: "prerequisites" alone fuzzy-matched MTH741's title
                entities = [e for e in entities if e.entity_type != "course" or
                            e.entity_ref.split(":", 1)[1].upper() in typed]
                if ambiguous is not None and any(c.entity_type == "course" for c in ambiguous.candidates):
                    ambiguous = None
                if not entities and "course" in types:
                    return RetrievalResult(plan_id=at, ask_type=at, empty_reason="NO_MATCH",
                                           empty_text=f"I couldn't find {', '.join(sorted(typed))} in my data.")
            if not entities:
                if ambiguous is not None and not (plan.get("ambiguous_ok") and "none" in plan["tools"]):
                    return RetrievalResult(plan_id=at, ask_type=at, ambiguous=ambiguous)
                # ambiguous_ok (MATERIAL): the search runs on the question's own words, so a subject that matches
                # several KB entities is no reason to ask "which do you mean" (benchmark M05, M06: Stirling,
                # semi-monocoque); it goes to the entity-free tools instead
                if "none" not in plan["tools"]:
                    what = f'"{searched[0]}"' if searched else "that"
                    return RetrievalResult(plan_id=at, ask_type=at, empty_reason="NO_MATCH",
                                           empty_text=f"I couldn't find {what} in my data.")

        key = self._key(at, [e.entity_ref for e in entities], args, self.kb_version(), ctx.model_dump(),
                        (now or datetime.min).date().isoformat())
        ttl = config.get("cache.ttl_s")
        with self._lock:
            hit = self._cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            turn_log.event("Retrieval: served from the result cache", {"ask_type": at})
            return hit[1].model_copy(deep=True)
        turn_log.event(f"Retrieval: plan {at}", {"tools": plan.get("tools"), "types": types, "searched": searched,
                                                 "entities": [e.entity_ref for e in entities]})

        rt = Runtime(reader=self.reader, ctx=ctx, now=now or __import__("demo_clock").now().astimezone(), kb=self.kb,
                     embedder=self.embedder, model=self.model,
                     resolve=lambda text, types=None, **kw: self.resolve(text, types, ctx=None, **kw))
        out = RetrievalResult(plan_id=at, ask_type=at)
        outs: list[tuple[str, ToolOut]] = []
        max_e = int(plan.get("max_entities", 1))
        todo: list[Optional[Candidate]] = entities[:max_e] if entities else [None]
        if plan.get("pairwise"):  # RELATION_PATH: one call for the pair, the second entity as the target
            args["target"] = entities[1] if len(entities) > 1 else None
            todo = todo[:1]
        def run(name: str, ent: Optional[Candidate], extra: Optional[dict[str, Any]] = None) -> ToolOut:
            t0 = time.perf_counter()
            args["prior_cards"] = [c for _, po in outs for c in po.cards]  # lecture_reasoning reads these
            try:
                o = TOOLS[name](rt, ent, args)
            except Exception as e:
                turn_log.event(f"Retrieval tool {name} RAISED {type(e).__name__}", str(e)[:800])
                raise
            if o.trace:
                turn_log.event(f"Retrieval tool {name}: fusion trace", o.trace)
            out.tool_calls.append({"tool": name, "entity": ent.entity_ref if ent else None,
                                   "rows": len(o.cards), "ms": round((time.perf_counter() - t0) * 1000, 1),
                                   "purpose": tool_purpose(name)[:160], **(extra or {}),
                                   **({"empty": o.empty_reason} if o.empty_reason else {}),
                                   **({"tried": o.tried} if o.tried else {}),
                                   **({"selected": o.trace.get("selected"), "legs_ms": o.trace.get("ms"),
                                       "vector_status": o.trace.get("vector_status")} if o.trace else {})})
            if o.trace:
                self.last_trace = o.trace
            return o

        for ent in todo:
            names = plan["tools"].get(ent.entity_type if ent else "none") or (plan["tools"].get("none") if ent is None
                                                                              else None)
            if not names:
                continue
            for name in names:
                outs.append((name, run(name, ent)))
        if (config.get("fallback.alt_type") and entities and searched and len(types) > 1
                and not any(c.entity_type != "lecture" for _, o in outs for c in o.cards)):
            # the subject resolved to a type whose links are empty ("where is SQL taught": the topic SQL has no
            # course, the skill SQL has five). Try the same words as the plan's other types, once, before the
            # answer is lectures only or nothing (RAG audit: WHERE_TAUGHT put topic before skill).
            used = {e.entity_type for e in entities}
            alt = [x for x in types if x not in used]
            for t in searched if alt else []:
                res = self.resolve(t, alt, ctx=ctx, type_priority=alt)
                if res.decision != "RESOLVED" or res.entity is None:
                    continue
                names = [n for n in plan["tools"].get(res.entity.entity_type) or []
                         if n not in ("material_search", "lecture_reasoning")]
                pre = [(n, run(n, res.entity, {"fallback": "alt_type"})) for n in names]
                if any(o.cards for _, o in pre):
                    outs = pre + outs
                    entities = [res.entity] + entities
                break
        if not outs:
            return RetrievalResult(plan_id=at, ask_type=at, empty_reason="OUT_OF_SCOPE")
        cap = config.get("cards.max_cards")
        cards: list[FactCard] = [c for _, o in outs for c in o.cards][:cap]
        out.cards = cards
        first = next((o for _, o in outs if o.cards), None)
        if first is not None and first.lead and len(entities) <= 1:
            out.lead = first.lead
            if at == "EXPLORE" and args.get("from_memory"):
                out.lead = "Going by what you've told me before, careers worth exploring:"
        if first is not None and first.truncated:
            out.truncated = first.truncated
        if not cards:
            empty = next((o for _, o in outs if o.empty_reason), outs[0][1])
            out.empty_reason = empty.empty_reason or "NOT_IN_KB"  # type: ignore[assignment]
            out.empty_text = empty.empty_text or "I don't have that in my data."
        listy = out.lead is not None and len(cards) > 1
        out.list_handle = self._key(at, [c.entity_ref for c in cards])[:10] if listy else None
        seen_refs: set[str] = set()
        for i, c in enumerate(cards):
            if c.entity_ref in seen_refs or c.entity_type in ("insight", "practice", "template", "rule", "lecture", "faculty"):
                continue
            seen_refs.add(c.entity_ref)
            label = c.fields.get("title") and f"{c.fields.get('code', '')} {c.fields['title']}".strip() or \
                c.fields.get("career") or c.fields.get("track") or c.fields.get("goal") or c.fields.get("skill") or \
                c.fields.get("topic") or c.entity_ref
            e = {"ref": c.entity_ref, "type": c.entity_type, "label": str(label), "list_id": out.list_handle,
                 "pos": len(out.entities) + 1 if listy else None}
            if c.fields.get("related_ref"):  # a career's name-matched goal or track (R-Q1 = B), for "make it a goal"
                e.update(related_ref=c.fields["related_ref"], related_label=c.fields["related_label"],
                         related_type=c.fields["related_type"])
            out.entities.append(e)
        for e in entities:  # the asked-about entity is shown too, even when a list of others answered
            if e.entity_ref not in seen_refs:
                out.entities.insert(0, {"ref": e.entity_ref, "type": e.entity_type, "label": e.label,
                                        "list_id": None, "pos": None})
        with self._lock:
            if len(self._cache) > 500:
                self._cache.clear()
            self._cache[key] = (time.time(), out.model_copy(deep=True))
        return out


def retrieval_from_env(kb: Any = None) -> Optional[Retrieval]:
    """None unless ORCH_RETRIEVAL=1 and the database is reachable; the kernel then answers as before."""
    if os.getenv("ORCH_RETRIEVAL", "0") != "1":
        return None
    try:
        return Retrieval.from_env(kb)
    except RetrievalUnavailable as e:
        log.warning("ORCH_RETRIEVAL=1 but retrieval is unavailable (%s); answering without it", e)
        return None
