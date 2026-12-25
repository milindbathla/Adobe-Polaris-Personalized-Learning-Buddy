"""Thin LiteLLM wrapper. All LLM and embedding calls go through here.

Adobe PS section 5 requires LiteLLM and env-configured model/key/endpoint, so
switching from Gemini to any other provider is only a change to LLM_MODEL.
Retries with exponential backoff cover timeouts and rate limits; every reply
must parse as JSON, and the caller validates it against a schema.
"""
from __future__ import annotations

import json
import os
import logging
import random
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import LLMSettings

log = logging.getLogger(__name__)

_EMBEDDING_CONFIG = Path(__file__).resolve().parents[1] / "data" / "seed" / "career_exploration" / "sources.json"

# How each embedding model is called, baked in so this works without the data/ dir (which is not shipped at runtime).
# Mirrors the "embedding" block of data/seed/career_exploration/sources.json (D61); the file, when present, wins.
# litellm_models: the name LiteLLM must send so OpenRouter accepts the call; dimensions: the stored KB vector size.
_EMBEDDING_DEFAULTS = {
    "litellm_models": {"openai/text-embedding-3-small": "openai/openai/text-embedding-3-small"},
    "api_bases": {"openai/text-embedding-3-small": "https://openrouter.ai/api/v1"},
    "dimensions": {"openai/text-embedding-3-small": 768},
}


def _embedding_route(model: str, chat_key: str, chat_base: str | None, timeout: float) -> tuple[str, dict[str, Any]]:
    """LiteLLM model name and kwargs for an embedding call. Embeddings have their own provider (D61): the stored KB
    vectors are openai/text-embedding-3-small served by OpenRouter, so sending the bare name with the chat settings
    went to OpenAI with an OpenRouter key and every call failed into lexical dedupe. The baked-in defaults give the
    LiteLLM name, endpoint and dimensions (the seed config overrides them when present); EMBEDDING_API_KEY / _BASE win."""
    e = _EMBEDDING_DEFAULTS
    try:  # the seed config, when the data/ dir is present, is the source of truth and overrides the defaults
        cfg = json.loads(_EMBEDDING_CONFIG.read_text(encoding="utf-8")).get("embedding") or {}
        e = {k: {**e.get(k, {}), **(cfg.get(k) or {})} for k in ("litellm_models", "api_bases", "dimensions")}
    except Exception:  # noqa: BLE001  no data/ dir: the baked-in defaults stand
        pass
    kw: dict[str, Any] = {"timeout": timeout}
    own_key = os.getenv("EMBEDDING_API_KEY")
    kw["api_key"] = own_key or chat_key
    base = os.getenv("EMBEDDING_API_BASE") or e["api_bases"].get(model) or (None if own_key else chat_base)
    if base:
        kw["api_base"] = base
    dims = e["dimensions"].get(model)
    if dims:
        kw["dimensions"] = int(dims)
    return e["litellm_models"].get(model, model), kw


@dataclass
class Usage:
    calls: int = 0
    failures: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    by_purpose: dict[str, int] = field(default_factory=dict)
    by_model: dict[str, int] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, purpose: str, resp: Any) -> None:
        with self._lock:
            self.calls += 1
            self.by_purpose[purpose] = self.by_purpose.get(purpose, 0) + 1
            u = getattr(resp, "usage", None)
            if u is not None:
                self.prompt_tokens += getattr(u, "prompt_tokens", 0) or 0
                self.completion_tokens += getattr(u, "completion_tokens", 0) or 0

    def as_dict(self) -> dict[str, Any]:
        return {"calls": self.calls, "failures": self.failures, "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens, "by_purpose": dict(self.by_purpose),
                "by_model": dict(self.by_model)}


class LLMError(RuntimeError):
    pass


# Only a fence that wraps the WHOLE reply: items often contain ```python snippets inside JSON strings.
_JSON_FENCE = re.compile(r"\A```(?:json)?\s*(.*?)```\s*\Z", re.S)


def parse_json(text: str) -> Any:
    return _repair_nul(_loads(text))


def _repair_nul(value: Any) -> Any:
    """Models sometimes type \\u0000b0 for \\u00b0, which parses to a NUL followed by "b0". Postgres cannot store a
    NUL, so one such character lost a whole generation job: restore the symbol, and drop any NUL left over."""
    if isinstance(value, str):
        if "\x00" not in value:
            return value
        return re.sub(r"\x00([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), value).replace("\x00", "")
    if isinstance(value, list):
        return [_repair_nul(v) for v in value]
    if isinstance(value, dict):
        return {_repair_nul(k): _repair_nul(v) for k, v in value.items()}
    return value


def _loads(text: str) -> Any:
    text = (text or "").strip()
    m = _JSON_FENCE.match(text)
    if m:
        text = m.group(1).strip()
    try:
        return json.loads(text, strict=False)  # tolerate raw newlines/tabs inside strings (code answers)
    except json.JSONDecodeError:
        pass
    # LaTeX in item text ("\Delta", "\sum") arrives as invalid JSON escapes: escape the backslash.
    fixed = _fix_escapes(text)
    for candidate in (fixed, _slice(fixed), _fix_commas(_slice(fixed))):
        try:
            return json.loads(candidate, strict=False)
        except json.JSONDecodeError:
            continue
    return json.loads(_slice(text), strict=False)


# Scan escape PAIRS left to right, so an already-valid "\\\\" is never split: "\\\\cdot" stays valid.
_ESCAPE_PAIR = re.compile(r"\\(u[0-9a-fA-F]{4}|.)", re.S)
_VALID_ESC = set('"\\/bfnrt')


def _fix_escapes(text: str) -> str:
    def sub(m: re.Match) -> str:
        nxt = m.group(1)
        if nxt == "'":
            return "'"  # \' is not JSON; it just means an apostrophe
        return m.group(0) if (nxt in _VALID_ESC or nxt.startswith("u") and len(nxt) == 5) else "\\\\" + nxt
    return _ESCAPE_PAIR.sub(sub, text)


def _fix_commas(text: str) -> str:
    """Last resort for a model that drops the comma between list items: '}<newline>{' -> '},<newline>{'."""
    return re.sub(r"\}(\s*\n\s*)\{", r"},\1{", text)


PARSE_FAILURE_LOG = os.getenv("LLM_PARSE_FAILURE_LOG", "")  # e.g. out/llm_parse_failures.jsonl
_pf_lock = threading.Lock()


def _record_parse_failure(purpose: str, model: str, e: json.JSONDecodeError, content: str | None) -> None:
    if not PARSE_FAILURE_LOG:
        return
    row = {"purpose": purpose, "model": model, "error": e.msg, "pos": e.pos, "len": len(content or ""),
           "content": content}
    with _pf_lock, open(PARSE_FAILURE_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _slice(text: str) -> str:
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    end = max(text.rfind("}"), text.rfind("]"))
    return text[start:end + 1] if start >= 0 and end > start else text


# Errors that kill a whole key (every model): blocked project, invalid key.
_KEY_DEAD = ("free tier is not available", "api_key_invalid", "api key not valid", "permission_denied",
             "has been suspended", "api key expired")
# Errors that kill one (model, key) route: model not offered to this key, out of credits for it.
_ROUTE_DEAD = ("no longer available to new users", "insufficient credit", "credit balance", "notfound")
_DAILY = ("perday", "per_day", "per day", "daily")
_RATE = ("429", "resource_exhausted", "ratelimit", "rate limit", "quota")
_TRANSIENT = ("503", "timeout", "unavailable", "apiconnection", "internalserver", "500", "overloaded",
              "high demand", "empty content",
              # OpenRouter reserves credit per in-flight request; it clears once concurrent calls settle
              "in-flight requests")


class RoutePool:
    """Rotates (model, key) routes.

    Models are tried in the configured order: a later model is used only once every key is
    exhausted for the earlier ones, so results stay on the preferred model as long as possible.
    Within a model, keys go round-robin. A route that hits its daily quota or is not offered is
    dropped for the session; a key that is blocked or invalid is dropped for every model; a
    per-minute rate limit only cools the route down.
    """

    def __init__(self, models: list[str], keys: list[str]):
        if not keys:
            raise RuntimeError("no API keys configured (LLM_API_KEYS or LLM_API_KEY)")
        self.models = list(dict.fromkeys(models))
        self.keys = list(dict.fromkeys(keys))
        self.dead: dict[tuple[str, str], str] = {}
        self.dead_keys: dict[str, str] = {}
        self.cool_until: dict[tuple[str, str], float] = {}
        self._i = 0
        self._lock = threading.Lock()

    def _live(self, model: str) -> list[tuple[str, str]]:
        return [(model, k) for k in self.keys if k not in self.dead_keys and (model, k) not in self.dead]

    def next(self) -> tuple[str, str]:
        while True:
            with self._lock:
                now = time.time()
                soonest = None
                for m in self.models:
                    live = self._live(m)
                    for _ in range(len(live)):
                        r = live[self._i % len(live)]
                        self._i += 1
                        if self.cool_until.get(r, 0) <= now:
                            return r
                    if live:
                        c = min(live, key=lambda x: self.cool_until.get(x, 0))
                        soonest = c if soonest is None or self.cool_until[c] < self.cool_until[soonest] else soonest
                if soonest is None:
                    raise LLMError("all (model, key) routes exhausted: " + json.dumps(self.status()))
                wait = max(0.0, self.cool_until.get(soonest, 0) - now)
            time.sleep(min(wait, 5.0) + 0.05)

    def kill_route(self, route: tuple[str, str], reason: str) -> None:
        with self._lock:
            if route not in self.dead:
                self.dead[route] = reason[:120]
                log.warning("route %s / key ...%s dropped: %s", route[0], route[1][-6:], reason[:120])

    def kill_key(self, key: str, reason: str) -> None:
        with self._lock:
            if key not in self.dead_keys:
                self.dead_keys[key] = reason[:120]
                log.warning("key ...%s dropped for all models: %s", key[-6:], reason[:120])

    def cool(self, route: tuple[str, str], seconds: float) -> None:
        with self._lock:
            self.cool_until[route] = time.time() + seconds

    def cool_model(self, model: str, seconds: float) -> None:
        with self._lock:
            until = time.time() + seconds
            for k in self.keys:
                self.cool_until[(model, k)] = max(self.cool_until.get((model, k), 0), until)

    def status(self) -> dict[str, Any]:
        return {"models": self.models, "keys": len(self.keys),
                "dead_keys": {f"...{k[-6:]}": r for k, r in self.dead_keys.items()},
                "dead_routes": {f"{m} / ...{k[-6:]}": r for (m, k), r in self.dead.items()},
                "live_routes": {m: len(self._live(m)) for m in self.models}}


def _short(e: Exception) -> str:
    s = str(e)
    i = s.find('"message"')
    return (s[i:i + 160] if i >= 0 else s[:160]).replace("\n", " ")


class LLMClient:
    def __init__(self, settings: LLMSettings | None = None):
        self.settings = settings or LLMSettings()
        self.settings.require()
        import litellm  # imported lazily so the deterministic modules work without it

        litellm.drop_params = True  # drop params (e.g. seed) a provider does not support
        litellm.suppress_debug_info = True
        self._litellm = litellm
        self.usage = Usage()
        self.keys = RoutePool(self.settings.models, self.settings.api_keys)
        self._local = threading.local()

    def last_model(self) -> str:
        """Model that served this thread's most recent successful call (for gen_meta / traceability)."""
        return getattr(self._local, "model", self.settings.model or "")

    def _kwargs(self, key: str) -> dict[str, Any]:
        kw: dict[str, Any] = {"api_key": key, "timeout": self.settings.timeout_s}
        if self.settings.api_base:
            kw["api_base"] = self.settings.api_base
        if self.settings.reasoning_effort:
            kw["reasoning_effort"] = self.settings.reasoning_effort
        return kw

    def complete_json(self, system: str, user: str, *, purpose: str, temperature: float = 0.0,
                      seed: int | None = None, max_tokens: int = 16384) -> Any:
        """Chat completion that must return JSON.

        Key-level failures (no credits, invalid, free tier blocked, model not offered on that key)
        drop the key and retry at once on the next one, without using up an attempt. Rate limits
        cool the key down and rotate. Transient errors and unparseable output back off and retry.
        """
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]

        def call(model: str, kw: dict[str, Any]) -> Any:
            if "gemma" in model:  # Gemma on the Gemini API: no JSON mode / thinking params
                kw.pop("reasoning_effort", None)
                rf = None
            else:
                rf = {"type": "json_object"}
            resp = self._litellm.completion(model=model, messages=messages, temperature=temperature, seed=seed,
                                            max_tokens=max_tokens, response_format=rf, **kw)
            self.usage.add(purpose, resp)
            content = resp.choices[0].message.content
            if not content:
                raise RuntimeError("empty content (finish_reason=%s)" % resp.choices[0].finish_reason)
            try:
                return parse_json(content)
            except json.JSONDecodeError as e:
                log.warning("%s: unparseable JSON from %s: %s at %r", purpose, model, e.msg,
                            (content or "")[max(0, e.pos - 80):e.pos + 40])
                _record_parse_failure(purpose, model, e, content)
                raise

        return self._with_routes(purpose, call)

    def complete_tools(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *, purpose: str,
                       temperature: float = 0.0, max_tokens: int = 4096) -> dict[str, Any]:
        """One function-calling turn (OpenAI tool format; LiteLLM maps it per provider). Returns the assistant
        message as a dict {role, content, tool_calls[{id, name, arguments(str)}]} plus the serving model.
        Same key rotation, cool-down and retry rules as complete_json."""

        def call(model: str, kw: dict[str, Any]) -> dict[str, Any]:
            if "gemma" in model:
                kw.pop("reasoning_effort", None)
            resp = self._litellm.completion(model=model, messages=messages, tools=tools, tool_choice="auto",
                                            temperature=temperature, max_tokens=max_tokens, **kw)
            self.usage.add(purpose, resp)
            msg = resp.choices[0].message
            calls = [{"id": c.id or f"call_{i}", "name": c.function.name, "arguments": c.function.arguments or "{}"}
                     for i, c in enumerate(getattr(msg, "tool_calls", None) or [])]
            if not calls and not (msg.content or "").strip():
                raise RuntimeError("empty content (finish_reason=%s)" % resp.choices[0].finish_reason)
            out = {"role": "assistant", "content": msg.content or "", "tool_calls": calls, "model": model,
                   "raw": msg.model_dump(exclude_none=True)}  # echo back as-is (keeps provider fields)
            u = getattr(resp, "usage", None)
            out["usage"] = {"prompt": getattr(u, "prompt_tokens", 0) or 0,
                            "completion": getattr(u, "completion_tokens", 0) or 0}
            # Gemini 3 thinking models need their thought signatures echoed back on the next turn
            extra = getattr(msg, "provider_specific_fields", None) or {}
            if extra:
                out["provider_specific_fields"] = extra
            return out

        return self._with_routes(purpose, call)

    def _with_routes(self, purpose: str, call) -> Any:
        last_err: Exception | None = None
        attempt = 0
        while attempt <= self.settings.max_retries:
            route = self.keys.next()
            model, key = route
            try:
                out = call(model, self._kwargs(key))
                self._local.model = model
                with self.usage._lock:
                    self.usage.by_model[model] = self.usage.by_model.get(model, 0) + 1
                return out
            except json.JSONDecodeError as e:
                last_err = e
            except LLMError:
                raise
            except ImportError as e:  # a local install problem, not the route's: never drop routes for it
                raise LLMError(f"{purpose}: {type(e).__name__}: {e}") from e
            except Exception as e:  # litellm maps provider errors to its own exception types
                last_err = e
                msg = f"{type(e).__name__} {e}".lower()
                if any(k in msg for k in _RATE):  # check before key errors: 429 bodies mention "billing"
                    if any(k in msg for k in _DAILY):
                        self.keys.kill_route(route, "daily quota exhausted")
                        continue  # rotate immediately; does not count as an attempt
                    self.keys.cool(route, 30 + 15 * attempt)
                    log.warning("%s: %s / ...%s rate-limited, rotating", purpose, model, key[-6:])
                    continue
                if any(k in msg for k in _KEY_DEAD):
                    self.keys.kill_key(key, _short(e))
                    continue
                if any(k in msg for k in _ROUTE_DEAD):
                    self.keys.kill_route(route, _short(e))
                    continue
                elif not any(k in msg for k in _TRANSIENT):
                    with self.usage._lock:
                        self.usage.failures += 1
                    raise LLMError(f"{purpose}: {type(e).__name__}: {str(e)[:300]}") from e
                else:
                    log.warning("%s: transient %s (attempt %d)", purpose, type(e).__name__, attempt + 1)
                    if any(k in msg for k in ("503", "unavailable", "overloaded", "high demand", "timeout")):
                        # model-wide overload: every key of this model waits, so the next attempt falls back
                        # to the next model in the chain instead of hammering the same one
                        self.keys.cool_model(model, 60 + 30 * attempt)
            attempt += 1
            time.sleep(min(30.0, 2 ** attempt + random.random()))
        with self.usage._lock:
            self.usage.failures += 1
        raise LLMError(f"{purpose}: failed after retries: {str(last_err)[:300]}")

    def embed(self, texts: list[str]) -> list[list[float]] | None:
        if not self.settings.embedding_model or not texts:
            return None
        try:
            model, kw = _embedding_route(self.settings.embedding_model, self.keys.next()[1],
                                         self.settings.api_base, self.settings.timeout_s)
            resp = self._litellm.embedding(model=model, input=texts, **kw)
            return [d["embedding"] if isinstance(d, dict) else d.embedding for d in resp.data]
        except Exception as e:
            log.warning("embedding failed, falling back to lexical dedupe: %s", e)
            return None
