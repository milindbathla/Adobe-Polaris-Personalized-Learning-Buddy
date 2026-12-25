"""Model access. Every real call goes through LiteLLM (CLAUDE.md 2); model, key and endpoint come from the
environment (config.py).

Backends share one shape: ``complete(messages, tools) -> Completion`` with OpenAI-style messages and tool schemas.
- LiteLLMBackend: the real model.
- OfflineBackend: used while the model is a placeholder (decision C4). Makes no call; the agent then answers with
  the state card and says the model is not configured.
- ScriptedBackend: tests; returns prepared completions in order.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol

from .config import ModelConfig

log = logging.getLogger(__name__)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    bad_json: Optional[str] = None  # the raw text when the model sent arguments that are not JSON


@dataclass
class Completion:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


OnText = Callable[[str], None]  # called with the reply text so far while it streams in


class Backend(Protocol):
    offline: bool

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 on_text: Optional[OnText] = None) -> Completion: ...


class LiteLLMBackend:
    offline = False

    def __init__(self, cfg: ModelConfig, timeout_s: float = 60.0):
        self.cfg, self.timeout_s = cfg, timeout_s

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 on_text: Optional[OnText] = None) -> Completion:
        """``on_text``: stream the call and report the reply text as it grows (the student sees it while it is
        written); the result is the same Completion either way."""
        import litellm

        kw: dict[str, Any] = {"model": self.cfg.model, "messages": messages, "timeout": self.timeout_s}
        if tools:
            kw["tools"] = tools
        if self.cfg.api_key:
            kw["api_key"] = self.cfg.api_key
        if self.cfg.api_base:
            kw["api_base"] = self.cfg.api_base
        if self.cfg.max_tokens:
            kw["max_tokens"] = self.cfg.max_tokens
        # Hidden reasoning tokens count against max_tokens, so keep it generous (config.py). drop_params removes the
        # setting for a model that does not take it. Low effort: most steps are a tool choice or a short answer.
        # A model's own setting (the reviewer runs at "minimal": it reads, it does not plan) wins over the shared one.
        effort = (self.cfg.reasoning_effort or os.getenv("CHAT_LLM_REASONING_EFFORT", "low")).strip()
        if effort:
            kw["reasoning_effort"] = effort
            kw["drop_params"] = True
        resp = self._streamed(litellm, kw, on_text) if on_text else litellm.completion(**kw)
        msg = resp.choices[0].message
        if not msg.content and not getattr(msg, "tool_calls", None):
            # an empty reply (reasoning used the whole budget, or the provider returned nothing): once more with
            # room to spare, never passed on as an answer
            log.warning("empty model reply (finish_reason=%s, usage=%s); retrying", resp.choices[0].finish_reason,
                        getattr(resp, "usage", None))
            if self.cfg.max_tokens:
                kw["max_tokens"] = self.cfg.max_tokens * 2
            kw["reasoning_effort"] = "low"
            resp = litellm.completion(**kw)
            msg = resp.choices[0].message
            if not msg.content and not getattr(msg, "tool_calls", None):
                raise RuntimeError(f"the model returned no text (finish_reason={resp.choices[0].finish_reason})")
        calls = []
        for tc in getattr(msg, "tool_calls", None) or []:
            raw = tc.function.arguments or "{}"
            try:
                args, bad = json.loads(raw), None
            except json.JSONDecodeError:
                args, bad = {}, raw
            calls.append(ToolCall(id=tc.id, name=tc.function.name, arguments=args if isinstance(args, dict) else {},
                                  bad_json=bad))
        return Completion(text=msg.content or "", tool_calls=calls)


    @staticmethod
    def _streamed(litellm: Any, kw: dict[str, Any], on_text: OnText) -> Any:
        """The same call, streamed: text deltas go to ``on_text`` as they come; the chunks are then put back
        together into one ordinary response (tool calls included) by LiteLLM itself."""
        chunks, text = [], ""
        for ch in litellm.completion(**kw, stream=True, stream_options={"include_usage": True}):
            chunks.append(ch)
            delta = ch.choices[0].delta if ch.choices else None
            piece = getattr(delta, "content", None) if delta is not None else None
            if piece:
                text += piece
                try:
                    on_text(text)
                except Exception:  # noqa: BLE001  showing the draft never breaks the reply
                    log.debug("on_text failed", exc_info=True)
        return litellm.stream_chunk_builder(chunks, messages=kw["messages"])


class OfflineBackend:
    """No model is configured. The agent handles this case itself (agent.py); this backend is never asked."""
    offline = True

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 on_text: Optional[OnText] = None) -> Completion:
        raise RuntimeError("no chat model configured (CHAT_LLM_MODEL is a placeholder)")


class ScriptedBackend:
    """Tests: each call returns the next prepared completion, and the messages it was given are kept."""
    offline = False

    def __init__(self, script: list[Completion]):
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 on_text: Optional[OnText] = None) -> Completion:
        self.calls.append({"messages": messages, "tools": [t["function"]["name"] for t in tools]})
        if not self.script:
            return Completion(text="(script ended)")
        out = self.script.pop(0)
        if on_text and out.text and not out.tool_calls:
            on_text(out.text)
        return out


def backend_for(cfg: ModelConfig, timeout_s: float = 60.0) -> Backend:
    return OfflineBackend() if cfg.offline else LiteLLMBackend(cfg, timeout_s)


def fn_name(tool: str) -> str:
    """Function-calling APIs accept only [a-zA-Z0-9_-]: dotted names travel as double underscores (as the
    gateway's own exported schemas do)."""
    return tool.replace(".", "__")


def tool_name(fn: str) -> str:
    return fn.replace("__", ".")
