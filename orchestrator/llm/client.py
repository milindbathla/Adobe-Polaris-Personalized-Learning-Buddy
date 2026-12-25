"""Every LLM call: one versioned prompt, one Pydantic output model, four layers of JSON safety (main 11.1).

1. Constrained decoding: LiteLLM ``response_format`` json_schema strict when the model supports it.
2. Validation on every response: Pydantic, then the caller's semantic check (quotes in Z1, ids known...).
3. Small schemas, split jobs: the callers (Stage A / Stage B ...) each pass their own small model.
4. Repair ladder: local repair (json_repair if installed, else built-in), then ONE retry carrying the
   validator's error, then ``None`` so the caller runs its deterministic fallback. Nothing invalid escapes.

Calls are cached on a hash of (prompt id+version, rendered input, schema, temperature), so re-runs are
repeatable (main 11 "Consistency and cost"). Without LLM_MODEL / LLM_API_KEY the NullBackend makes every
call fall back immediately, and the whole orchestrator still works deterministically.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

from pydantic import BaseModel, ValidationError

from orchestrator.contracts.schemas import LLMCallLog
from orchestrator.kernel import turn_log

log = logging.getLogger(__name__)
HERE = Path(__file__).resolve().parent
PROMPTS_DIR = HERE / "prompts"


# ---------------------------------------------------------------- prompts and skills
class PromptLibrary:
    """prompts/<id>.md. A prompt's version is its header tag plus a content hash (logged per call)."""

    def __init__(self, root: Path = PROMPTS_DIR):
        self.root = root
        self._cache: dict[str, tuple[str, str]] = {}

    def get(self, prompt_id: str) -> tuple[str, str]:
        if prompt_id not in self._cache:
            text = (self.root / f"{prompt_id.lower()}.md").read_text(encoding="utf-8")
            m = re.match(r"<!-- (SP-[A-Z-]+) (v\d+) -->\n", text)
            tag = m.group(2) if m else "v1"
            body = text[m.end():] if m else text
            self._cache[prompt_id] = (body, f"{tag}-{hashlib.sha1(body.encode()).hexdigest()[:8]}")
        return self._cache[prompt_id]

    _DATA_FENCE_LINE = re.compile(r"(?im)^([ \t]*)(END DATA|DATA)([ \t]*)$")

    def render(self, prompt_id: str, values: dict[str, Any]) -> tuple[str, str, str]:
        """-> (system, user, version). Text from DATA to END DATA goes in the user message (spotlighting)."""
        body, version = self.get(prompt_id)

        def render_part(tpl: str, escape_fences: bool) -> str:
            def sub(m: re.Match) -> str:
                v = values.get(m.group(1), "")
                s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
                if escape_fences:
                    # Untrusted values live inside DATA ... END DATA; neutralize boundary lines so they cannot break out.
                    s = self._DATA_FENCE_LINE.sub(r"\1[\2]\3", s)
                return s

            return re.sub(r"\{\{([a-z0-9_]+)\}\}", sub, tpl)

        # Split on the template's DATA marker before substituting values so untrusted text cannot shift into system.
        i = body.rfind("\nDATA\n")
        if i < 0:
            return render_part(body, escape_fences=False).strip(), "", version
        sys_tpl, user_tpl = body[:i], body[i + 1:]
        return render_part(sys_tpl, escape_fences=False).strip(), render_part(user_tpl, escape_fences=True).strip(), version


# ---------------------------------------------------------------- JSON repair
_FENCE = re.compile(r"\A\s*```(?:json)?\s*(.*?)```\s*\Z", re.S)


def repair_json(text: str) -> Any:
    """Deterministic local repair (11.1 ladder step 1). Raises ValueError if nothing parses."""
    try:
        import json_repair  # type: ignore

        out = json_repair.loads(text)
        if out not in ("", None):
            return out
    except ImportError:
        pass
    except Exception:  # noqa: BLE001
        pass
    t = (text or "").strip()
    m = _FENCE.match(t)
    if m:
        t = m.group(1).strip()
    s, e = t.find("{"), t.rfind("}")
    if s >= 0 and e > s:
        t = t[s:e + 1]
    t = re.sub(r",\s*([}\]])", r"\1", t)            # trailing commas
    t = re.sub(r"(?<=[{,])\s*'([^']+)'\s*:", r'"\1":', t)  # single-quoted keys
    t = t.replace("“", '"').replace("”", '"')
    try:
        return json.loads(t)
    except json.JSONDecodeError as e:
        raise ValueError(f"unrepairable JSON: {e}") from e


# ---------------------------------------------------------------- backends
class Backend(Protocol):
    name: str
    strict: bool

    def complete(self, call: str, system: str, user: str, schema: Optional[dict[str, Any]],
                 temperature: float) -> tuple[str, int, int]: ...


    def embed(self, texts: list[str]) -> Optional[list[list[float]]]: ...


class NullBackend:
    """No model configured: every call fails fast so the caller's fallback runs."""
    name = "none"
    strict = False

    def complete(self, call, system, user, schema, temperature):
        raise LLMUnavailable("no LLM configured (set LLM_MODEL and LLM_API_KEY)")


    def embed(self, texts):
        return None


class LLMUnavailable(RuntimeError):
    pass


def _embedding_cfg(model: str) -> dict[str, Any]:
    """Per-model embedding settings from the shared seed config (data/seed/career_exploration/sources.json, D61):
    dimensions, default endpoint and the LiteLLM model name. Without the data/seed dir (removed 2026-12-06) the
    baked-in defaults of assessment_agent/llm_client.py, as in backend/app/ingest/careers._embedding_cfg."""
    try:
        from pathlib import Path
        p = Path(__file__).resolve().parents[2] / "data" / "seed" / "career_exploration" / "sources.json"
        e = json.loads(p.read_text(encoding="utf-8")).get("embedding") or {}
    except FileNotFoundError:
        from assessment_agent.llm_client import _EMBEDDING_DEFAULTS as e
    except Exception:  # noqa: BLE001
        return {}
    return {"dimensions": (e.get("dimensions") or {}).get(model), "api_base": (e.get("api_bases") or {}).get(model),
            "litellm_model": (e.get("litellm_models") or {}).get(model)}


ROUTE_COOLDOWN_S = {"rate": 60.0, "quota": 3600.0, "dead": float("inf")}


def _route_failure(e: Exception) -> Optional[str]:
    """How long a (model, key) route should rest after this error, or None when the error is about the request
    (bad schema, bad JSON) and another route would fail the same way."""
    msg = str(e).lower()
    code = getattr(e, "status_code", None)
    if code in (401, 403, 404) or any(w in msg for w in ("api key not valid", "permission", "not found",
                                                         "free tier is not available", "billing")):
        return "dead"
    if "per day" in msg or "daily" in msg or "perday" in msg:
        return "quota"
    if code == 429 or "ratelimit" in type(e).__name__.lower() or "quota" in msg or "rate limit" in msg:
        return "rate"
    if "timeout" in type(e).__name__.lower() or code in (500, 502, 503, 504):
        return "rate"
    return None


class LiteLLMBackend:
    """LLM_MODEL(S) / LLM_API_KEY(S) / LLM_API_BASE / EMBEDDING_MODEL only (PS section 5).

    Routes are every (model, key) pair, preferred model and first key first. A rate-limited, out-of-quota or dead
    route rests (ROUTE_COOLDOWN_S) and the call moves to the next one, as the assessment engine's client does. With
    one key the chat lost whole turns to the free tier's per-minute limit (persona probe 2026-11-29)."""

    def __init__(self, model: str, api_key: str, api_base: Optional[str] = None,
                 embedding_model: Optional[str] = None, timeout_s: float = 30.0,
                 models: Optional[list[str]] = None, keys: Optional[list[str]] = None):
        os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # no price list download
        import litellm  # lazy: the rest of the package works without it

        litellm.drop_params = True
        litellm.suppress_debug_info = True
        self._l = litellm
        self.name = model
        self.model, self.key, self.base, self.emb = model, api_key, api_base, embedding_model
        self.timeout = timeout_s
        ms = list(dict.fromkeys([model] + [m for m in (models or []) if m]))
        ks = list(dict.fromkeys([api_key] + [k for k in (keys or []) if k]))
        self.routes: list[tuple[str, str]] = [(m, k) for m in ms for k in ks]
        self._rest: dict[int, float] = {}       # route index -> monotonic time it may be used again
        self._route_lock = threading.Lock()
        self.last_route: Optional[int] = None
        try:  # litellm's retry path imports tenacity; without it every retried call raised (persona probe)
            import tenacity  # noqa: F401
            self._retries_ok = True
        except ImportError:
            self._retries_ok = False
            log.error("tenacity is not installed (requirements.txt): LLM calls run without retries")
        self._strict_refused: set[str] = set()  # call names whose strict schema the provider refused (400)
        # Plain JSON mode with the schema stated in the prompt is the default; strict json_schema is opt-in
        # (LLM_STRICT_SCHEMA=1). Velona refused strict mode for some schemas, which cost one failed call per call
        # name and process before the JSON retry (CHE_SDE_Y1 N7 / C-L; user decision 2026-11-30, D67). Replies are
        # validated against the Pydantic model and repaired either way.
        try:
            self.strict = os.getenv("LLM_STRICT_SCHEMA", "0").strip() == "1" and \
                bool(litellm.supports_response_schema(model=model))
        except Exception:  # noqa: BLE001
            self.strict = False
        log.info("LLM %s runs in %s mode", model, "STRICT json_schema" if self.strict else "plain JSON")

    def _kw(self, key: Optional[str] = None) -> dict[str, Any]:
        # With a backup route, a stalled call moves straight to it: retrying the same route waited the whole timeout
        # twice (45 s + 45 s) before the backup was tried (latency report, R-LAT1). One route alone keeps its retries.
        kw: dict[str, Any] = {"api_key": key or self.key, "timeout": self.timeout,
                              "num_retries": (0 if len(self.routes) > 1 else 2) if self._retries_ok else 0}
        if self.base:
            kw["api_base"] = self.base
        # reasoning models (gpt-5-mini) default to medium effort, which made chat turns take 21-108 s in the
        # ChE -> CS journey (P16). The same variable the assessment engine reads; drop_params removes it for models
        # that do not take it.
        effort = os.getenv("LLM_REASONING_EFFORT", "low").strip()
        if effort:
            kw["reasoning_effort"] = effort
        # every orchestrator call returns one small JSON object; without a cap a credit-metered provider (OpenRouter)
        # reserves the model's whole output window and refuses with 402 "maximum cost exceeds your available credits"
        # (S1 simulation: 37 of 40 calls refused while the same prompts with a cap cost ~50 output tokens)
        cap = os.getenv("ORCH_LLM_MAX_TOKENS", "2048").strip()
        if cap and cap != "0":
            kw["max_tokens"] = int(cap)
        return kw

    def complete(self, call, system, user, schema, temperature):
        # a schema with a free-form object (a dict field) cannot be expressed in OpenAI strict mode;
        # OpenAI-compatible endpoints refuse the whole request (S1 simulation: every pa.respond on gpt-4o -> 400). Such a
        # call goes in JSON mode; the reply is validated against the Pydantic model and repaired as usual.
        strict = (self.strict and schema is not None and strict_expressible(schema)
                  and call not in self._strict_refused)
        if strict:
            rf: Any = {"type": "json_schema", "json_schema": {"name": call.replace(".", "_"), "schema": schema,
                                                              "strict": True}}
            try:
                (text, _), tin, tout = self._send(system, user, temperature, call=call, rf=rf)
                return text, tin, tout
            except Exception as e:  # noqa: BLE001
                if not self._is_bad_request(e):
                    raise
                # the provider refused a schema strict_expressible accepted (Velona gpt-5.4 on the WHAT_IF slot union,
                # UPSC journey): JSON mode with the schema stated, and this call name stays in JSON mode from now on
                log.warning("strict schema refused for %s (%s); retrying in JSON mode", call, str(e)[:160])
                self._strict_refused.add(call)
        if schema is not None:
            # JSON mode carries no shape: state it (as testing/journey_4yr/llm.py's pooled backend does)
            system = (system + "\n\nReturn ONLY one JSON object that validates against this JSON Schema:\n"
                      + json.dumps(schema, separators=(",", ":")))
        (text, _), tin, tout = self._send(system, user, temperature, call=call, rf={"type": "json_object"})
        return text, tin, tout


    def _send(self, system: str, user: str, temperature: float, rf: Any = None, call: str = "",
              msgs: Optional[list[dict[str, Any]]] = None, extra: Optional[dict[str, Any]] = None
              ) -> tuple[tuple[str, Any], int, int]:
        """-> ((text, message), tokens in, tokens out)."""
        if msgs is None:
            msgs = [{"role": "system", "content": system}] + ([{"role": "user", "content": user}] if user else [])
        last: Optional[Exception] = None
        for i in self._route_order(call):
            m, k = self.routes[i]
            try:
                resp = self._l.completion(model=m, messages=msgs, temperature=temperature,
                                          **(extra or {"response_format": rf}), **self._kw(k))
            except Exception as e:  # noqa: BLE001
                kind = _route_failure(e)
                if kind is None:
                    raise  # about the request itself: the caller's repair / JSON-mode path handles it
                timed_out = "timeout" in type(e).__name__.lower()
                with self._route_lock:
                    until = time.monotonic() + ROUTE_COOLDOWN_S[kind]
                    # a timeout is the model being slow, not one key's quota: rest that model on every key, so the
                    # next try goes to the next model in LLM_MODELS instead of waiting on the same model again
                    for j, (mj, _kj) in enumerate(self.routes):
                        if j == i or (timed_out and mj == m):
                            self._rest[j] = until
                log.warning("LLM route %d (%s) resting (%s%s): %s", i, m, kind, ", every key" if timed_out else "",
                            type(e).__name__)
                turn_log.event(f"LLM route {i} ({m}) failed for `{call}`, resting it ({kind})",
                               f"{type(e).__name__}: {str(e)[:300]}")
                last = e
                continue
            self.last_route = i
            self.last_route_name = f"{m} (route {i})"
            break
        else:
            turn_log.event(f"No LLM route available for `{call}`", "every route is resting (rate limit, quota or "
                           "timeout) or failed just now")
            raise last or LLMUnavailable("every LLM route is resting (rate limit or quota)")
        try:
            self.last_reasoning = getattr(resp.choices[0].message, "reasoning_content", None)
        except (AttributeError, IndexError):
            self.last_reasoning = None
        u = getattr(resp, "usage", None)
        msg = resp.choices[0].message
        return ((msg.content or "", msg), getattr(u, "prompt_tokens", 0) or 0, getattr(u, "completion_tokens", 0) or 0)

    def _route_order(self, call: str = "") -> list[int]:
        now = time.monotonic()
        with self._route_lock:
            live = [i for i in range(len(self.routes)) if self._rest.get(i, 0.0) <= now]
        # Learning calls (facts, Emo-Learn) run after the reply and are short classifications: they try the light
        # model first (ORCH_LLM_LIGHT_MODEL, e.g. gpt-5-mini); the reply's own calls keep the main model. Every route
        # stays as a fallback either way.
        light = os.getenv("ORCH_LLM_LIGHT_MODEL", "").strip()
        prefixes = tuple(p.strip() for p in os.getenv("ORCH_LLM_LIGHT_CALLS", "pa.,el.,guard").split(",") if p.strip())
        if light and call.startswith(prefixes):
            live.sort(key=lambda i: self.routes[i][0] != light)
        return live

    def _is_bad_request(self, e: Exception) -> bool:
        cls = getattr(self._l, "BadRequestError", None)
        return (isinstance(cls, type) and isinstance(e, cls)) or getattr(e, "status_code", None) == 400

    def _embed_kw(self) -> dict[str, Any]:
        """Embeddings have their own endpoint. A local ollama/ model goes to EMBEDDING_API_BASE (default the local
        server) with no key, so no secret leaves for it; a hosted model uses EMBEDDING_API_BASE when set, else the
        chat provider. The chat-only options (reasoning effort, output cap) are not sent. Before this, an ollama/
        model was sent to the chat api_base (UPSC journey: Velona) and memory fell back to lexical similarity."""
        kw: dict[str, Any] = {"timeout": self.timeout, "num_retries": 2 if self._retries_ok else 0}
        base = os.getenv("EMBEDDING_API_BASE") or None
        if str(self.emb).startswith("ollama/"):
            kw["api_base"] = base or "http://localhost:11434"
            return kw
        # a hosted embedding model: its own key (EMBEDDING_API_KEY, D61) and endpoint, else the chat provider's
        cfg = _embedding_cfg(str(self.emb))
        kw["api_key"] = os.getenv("EMBEDDING_API_KEY") or self.key
        base = base or cfg.get("api_base") or (None if os.getenv("EMBEDDING_API_KEY") else self.base)
        if base:
            kw["api_base"] = base
        if cfg.get("dimensions"):
            kw["dimensions"] = int(cfg["dimensions"])
        return kw

    def embed(self, texts):
        if not self.emb or not texts:
            return None
        try:
            call_model = _embedding_cfg(str(self.emb)).get("litellm_model") or self.emb
            r = self._l.embedding(model=call_model, input=texts, **self._embed_kw())
            return [d["embedding"] if isinstance(d, dict) else d.embedding for d in r.data]
        except Exception as e:  # noqa: BLE001
            log.warning("embedding failed (%s); lexical similarity is used instead", e)
            return None


def _openrouter_key(model: Optional[str]) -> Optional[str]:
    """OPENROUTER_API_KEY for an openrouter/ model when no other key is set, so the one OpenRouter key in .env
    serves the chat too (the call still goes through LiteLLM)."""
    if model and model.startswith("openrouter/"):
        return os.getenv("OPENROUTER_API_KEY") or None
    return None


def backend_from_env() -> Backend:
    try:
        from assessment_agent import config as _cfg  # noqa: F401  (loads .env the same way)
    except Exception:  # noqa: BLE001
        pass
    # The chatbot may use its own provider (ORCH_LLM_MODEL / ORCH_LLM_MODELS / ORCH_LLM_API_BASE / ORCH_LLM_API_KEY),
    # while the assessment engine and flashcards keep the shared LLM_* settings. With an OpenAI-compatible gateway
    # (Velona) the model is "openai/<gateway model id>"; the key comes from VELONA_API_KEY when the base is Velona's,
    # so it is kept in one place in .env.
    orch_base = os.getenv("ORCH_LLM_API_BASE") or ""
    if os.getenv("ORCH_LLM_MODEL") or os.getenv("ORCH_LLM_MODELS"):
        models = [m.strip() for m in (os.getenv("ORCH_LLM_MODELS") or "").split(",") if m.strip()]
        model = os.getenv("ORCH_LLM_MODEL") or models[0]
        key = os.getenv("ORCH_LLM_API_KEY") or (os.getenv("VELONA_API_KEY") if "velona" in orch_base else None) \
            or _openrouter_key(model)
        keys = [key] if key else []
        base = orch_base or None
    else:
        keys = [k.strip() for k in (os.getenv("LLM_API_KEYS") or "").split(",") if k.strip()]
        models = [m.strip() for m in (os.getenv("LLM_MODELS") or "").split(",") if m.strip()]
        model = os.getenv("LLM_MODEL") or (models[0] if models else None)
        key = os.getenv("LLM_API_KEY") or (keys[0] if keys else None) or _openrouter_key(model)
        base = os.getenv("LLM_API_BASE") or None
    if not model or not key:
        return NullBackend()
    try:
        return LiteLLMBackend(model, key, base, os.getenv("EMBEDDING_MODEL") or None,
                              float(os.getenv("ORCH_LLM_TIMEOUT_S", "30")), models=models, keys=keys)
    except ImportError:
        log.warning("litellm is not installed; running without an LLM")
        return NullBackend()


# ---------------------------------------------------------------- strict JSON Schema
def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic schema made strict-mode friendly: every property required, additionalProperties false."""
    sch = model.model_json_schema()

    def walk(n: Any, names: bool = False) -> None:
        if isinstance(n, dict):
            if n.get("type") == "object" and "properties" in n:
                n["required"] = list(n["properties"])
                n.setdefault("additionalProperties", False)
            if not names:  # a "properties" map's keys are field names: a field called "title" stays
                for k in ("title", "default"):
                    n.pop(k, None)
            for k, v in n.items():
                walk(v, k in ("properties", "$defs") and not names)
        elif isinstance(n, list):
            for v in n:
                walk(v)

    walk(sch)
    return sch


def strict_expressible(schema: Any) -> bool:
    """False when some object in the schema is free-form (no listed properties, or additionalProperties not false):
    OpenAI-style strict structured output requires every object to list its keys."""
    if isinstance(schema, dict):
        if schema.get("type") == "object" and (not schema.get("properties") or
                                               schema.get("additionalProperties", False) is not False):
            return False
        return all(strict_expressible(v) for v in schema.values())
    if isinstance(schema, list):
        return all(strict_expressible(v) for v in schema)
    return True


# ---------------------------------------------------------------- the structured caller
class StructuredLLM:
    def __init__(self, backend: Optional[Backend] = None, prompts: Optional[PromptLibrary] = None,
                 cache: bool = True, max_calls_per_turn: int = int(os.getenv("ORCH_MAX_LLM_CALLS_PER_TURN", "8"))):
        self.backend = backend or backend_from_env()
        self.prompts = prompts or PromptLibrary()
        self._cache: dict[str, Any] = {} if cache else None  # type: ignore[assignment]
        self._lock = threading.Lock()
        self.max_calls_per_turn = max_calls_per_turn
        self._local = threading.local()
        self.failures_today = 0
        self.breaker_threshold = int(os.getenv("ORCH_BREAKER_FAILURES", "20"))
        # The breaker counts per call family ("dm", "pa", "el", ...): Emo-Learn makes ~10 classifier calls a turn,
        # and when those failed they used to open the one shared breaker within two turns, taking the conversation
        # model offline with them (todo board fixes 2026-12-02, test_failure_injection).
        self._family_failures: dict[str, int] = {}

    @staticmethod
    def family(call: str) -> str:
        return call.split(".", 1)[0]

    def breaker_open(self, call: str) -> bool:
        return self._family_failures.get(self.family(call), 0) >= self.breaker_threshold

    @property
    def available(self) -> bool:
        return not isinstance(self.backend, NullBackend)

    # per-turn call budget (9.3 "at most 5 LLM calls per turn"); background work uses its own budget
    def start_turn(self) -> None:
        self._local.calls = 0

    def _spend(self) -> bool:
        n = getattr(self._local, "calls", 0)
        if n >= self.max_calls_per_turn:
            return False
        self._local.calls = n + 1
        return True

    def call(self, call: str, prompt_id: str, values: dict[str, Any], model: type[BaseModel], *,
             temperature: float = 0.0, check: Optional[Callable[[BaseModel], Optional[str]]] = None,
             system_override: Optional[str] = None, budgeted: bool = True
             ) -> tuple[Optional[BaseModel], LLMCallLog]:
        """-> (validated object or None, audit log row). ``check`` returns an error string or None."""
        system, user, version = self.prompts.render(prompt_id, values)
        if system_override:
            system = system_override
        schema = strict_schema(model)
        logrow = LLMCallLog(call=call, model=self.backend.name, prompt_version=f"{prompt_id}:{version}",
                            schema_mode="STRICT" if getattr(self.backend, "strict", False) else "JSON")
        key = hashlib.sha256(json.dumps([prompt_id, version, system, user, model.__name__, temperature],
                                        sort_keys=True, default=str).encode()).hexdigest()
        if self._cache is not None and key in self._cache:
            with self._lock:
                hit = self._cache[key]
            turn_log.event(f"Model call `{call}` answered from cache ({prompt_id})", hit)
            return (model.model_validate(hit) if hit is not None else None), logrow
        if not self.available or self.breaker_open(call) or (budgeted and not self._spend()):
            turn_log.event(f"Model call `{call}` SKIPPED ({prompt_id})",
                           {"no_model": not self.available, "breaker_open": self.breaker_open(call),
                            "turn_budget_spent": bool(budgeted and self.available and not self.breaker_open(call))})
            logrow.fallback, logrow.valid_first_try = True, False
            return None, logrow

        def attempt(sys_msg: str, usr: str) -> tuple[Optional[BaseModel], Optional[str], int]:
            t0 = time.perf_counter()
            try:
                text, tin, tout = self.backend.complete(call, sys_msg, usr, schema, temperature)
            except Exception as e:  # noqa: BLE001  timeout, rate limit, provider error
                # the prompt only when it reached a provider: "no route" failures would repeat it for nothing
                sent = not isinstance(e, LLMUnavailable)
                turn_log.section(f"Model call `{call}` FAILED after {round((time.perf_counter() - t0) * 1000)} ms "
                                 f"({prompt_id})", [("error", f"{type(e).__name__}: {str(e)[:500]}")] +
                                 ([("system prompt", sys_msg), ("user prompt", usr)] if sent else []))
                return None, f"call failed: {type(e).__name__}: {str(e)[:200]}", -1
            obj_, err_, rep_ = check_text(text)
            route = getattr(self.backend, "last_route_name", None) or getattr(self.backend, "name", "?")
            turn_log.section(
                f"Model call `{call}` via {route}, {round((time.perf_counter() - t0) * 1000)} ms, "
                f"{tin} in / {tout} out tokens ({prompt_id}) -> " + ("valid" if obj_ is not None else f"REJECTED: {err_}"),
                [("system prompt", sys_msg), ("user prompt", usr),
                 ("model reasoning (only when the provider returns it)", getattr(self.backend, "last_reasoning", None)),
                 ("raw reply", text)])
            logrow.tokens_in += tin
            logrow.tokens_out += tout
            return obj_, err_, rep_

        def check_text(text: str) -> tuple[Optional[BaseModel], Optional[str], int]:
            repaired = 0
            try:
                data = json.loads(text)
            except (json.JSONDecodeError, TypeError):
                try:
                    data = repair_json(text)
                    repaired = 1
                except ValueError as e:
                    return None, str(e), 0
            try:
                obj = model.model_validate(data)
            except ValidationError as e:
                return None, f"schema: {e.errors()[:3]}", repaired
            err = check(obj) if check else None
            if err:
                return None, f"semantic check: {err}", repaired
            return obj, None, repaired

        obj, err, rep = attempt(system, user)
        if rep > 0:
            logrow.repairs = 1
        if obj is None:
            logrow.valid_first_try = False
            if rep == -1 and "call failed" in (err or ""):
                pass  # provider error: retry once below anyway
            retry_user = (user + "\n\nYour previous output was rejected: " + (err or "invalid") +
                          "\nOutput only JSON matching the schema.")
            obj, err2, rep2 = attempt(system, retry_user)
            logrow.repairs = min(2, logrow.repairs + 1 + (1 if rep2 > 0 else 0))
            if obj is None:
                logrow.fallback = True
                with self._lock:
                    self.failures_today += 1
                    fam = self.family(call)
                    self._family_failures[fam] = self._family_failures.get(fam, 0) + 1
                    if re.search(r"auth|api key|401|403", f"{err} {err2}", re.I):
                        # a rejected key will not heal within the day: open the breaker now so replies say the
                        # model is down instead of 20 silent "did you mean" turns (problem 8)
                        self._family_failures[fam] = max(self._family_failures[fam], self.breaker_threshold)
                log.info("%s fell back: %s / %s", call, err, err2)
        elif rep == 0:
            logrow.valid_first_try = True
        if self._cache is not None and obj is not None:
            with self._lock:
                self._cache[key] = obj.model_dump(mode="json")
        return obj, logrow


    def embed(self, texts: list[str]) -> Optional[list[list[float]]]:
        try:
            return self.backend.embed(texts)
        except Exception:  # noqa: BLE001
            return None


class ScriptedBackend:
    """Test backend: ``responses[call]`` is a string, dict, list (consumed in order) or callable(system, user)."""
    name = "scripted/model"

    def __init__(self, responses: Optional[dict[str, Any]] = None, strict: bool = False):
        self.responses = dict(responses or {})
        self.strict = strict
        self.calls: list[tuple[str, str, str]] = []

    def complete(self, call, system, user, schema, temperature):
        self.calls.append((call, system, user))
        r = self.responses.get(call)
        if r is None:
            raise LLMUnavailable(f"no scripted response for {call}")
        if isinstance(r, list):
            if not r:
                raise LLMUnavailable(f"scripted responses for {call} used up")
            r = r.pop(0)
        if callable(r):
            r = r(system, user)
        if isinstance(r, Exception):
            raise r
        return (r if isinstance(r, str) else json.dumps(r)), 100, 50


    def embed(self, texts):
        return None
