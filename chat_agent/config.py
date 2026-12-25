"""Settings, all from environment variables (CLAUDE.md 2: model names, keys and endpoints never live in code).

Models are placeholders until decision C4 is made. A model name starting with ``placeholder/`` means "no model":
the agent then runs without any model call (llm.OfflineBackend), so the whole service works with no key at all.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

PLACEHOLDER_PREFIX = "placeholder/"


def _env(*names: str, default: str = "") -> str:
    for n in names:
        v = os.getenv(n)
        if v:
            return v
    return default


def _key_for(model: str, *names: str) -> str:
    return _env(*names) or (_env("OPENROUTER_API_KEY") if model.startswith("openrouter/") else "")


@dataclass(frozen=True)
class ModelConfig:
    model: str
    api_key: str
    api_base: str
    # Output-token cap per call; 0 = none. Without it OpenRouter reserves the model's whole output window against
    # the credit and refuses with 402 (same reason as ORCH_LLM_MAX_TOKENS). Hidden reasoning tokens count against it:
    # at 2048 a long reasoning pass used it all and the reply came back empty, so it is generous.
    max_tokens: int = 0
    # reasoning effort for this model only ("minimal", "low", ...); empty = CHAT_LLM_REASONING_EFFORT (default low)
    reasoning_effort: str = ""

    @property
    def offline(self) -> bool:
        return not self.model or self.model.startswith(PLACEHOLDER_PREFIX)


@dataclass(frozen=True)
class Settings:
    main: ModelConfig
    sub: ModelConfig
    gateway_url: str
    gateway_key: str
    orch_url: str              # the orchestrator: the student's memory (mem0) lives behind it
    orch_key: str
    database_url: str
    api_key: str               # the key callers (the website) must send; empty = open (local dev only)
    max_steps: int             # model calls per turn
    max_subagent_steps: int
    subagent_timeout_s: float
    max_parallel_subagents: int
    card_ttl_days: int
    tool_result_chars: int     # a tool result is cut to this many characters before it goes to the model
    recent_turns: int          # earlier turns of this session sent with each request
    timeout_s: float           # one model call
    pasted_chars: int = 12000  # of each pasted or attached text; the website sends up to this much (ATTACH_CHARS)
    # the reply's course codes and ids are checked against what the turn actually read (D134)
    grounding_check: bool = True
    # latency and token settings (D183); every one can be changed in the environment without touching code
    last_step_note: bool = True              # the last allowed model call is told to answer now (CHAT_LAST_STEP_NOTE)
    routing: bool = True                     # simple turns go to the simple model (CHAT_ROUTING); needs the guard model
    simple: Optional["ModelConfig"] = None   # CHAT_SIMPLE_MODEL; empty = the subagent model
    # CHAT_REVIEW: reads (facts were read and no card was made; default) | writes (a card was made) | tools (any tool
    # was used) | off. A card is built by code and runs only when tapped, so a card turn is not held up by a review.
    review_mode: str = "reads"
    review: Optional["ModelConfig"] = None   # CHAT_REVIEW_MODEL; empty = the subagent model, at minimal reasoning
    follow_ups: bool = True                  # CHAT_FOLLOW_UPS: the "you could ask next" chips, made beside the reply
    stream: bool = True                      # CHAT_STREAM: the reply text shows in the progress line as it is written
    prefetch: tuple = ("record", "plan", "plans", "week", "deadlines", "work")  # CHAT_PREFETCH: reads made before the first call

    @classmethod
    def from_env(cls) -> "Settings":
        # CHAT_LLM_* first, then the shared LLM_* settings. The default model is a placeholder (decision C4: TBD).
        # An openrouter/ model with no key of its own uses OPENROUTER_API_KEY (still called through LiteLLM).
        base = _env("CHAT_LLM_API_BASE", "LLM_API_BASE")
        cap = int(_env("CHAT_LLM_MAX_TOKENS", default="8192"))
        main_model = _env("CHAT_LLM_MODEL", default="placeholder/main-agent")
        sub_model = _env("CHAT_SUBAGENT_MODEL", default="placeholder/subagent")
        key = _key_for(main_model, "CHAT_LLM_API_KEY", "LLM_API_KEY")
        main = ModelConfig(main_model, key, base, cap)
        sub = ModelConfig(sub_model, _key_for(sub_model, "CHAT_SUBAGENT_API_KEY", "CHAT_LLM_API_KEY", "LLM_API_KEY"),
                          _env("CHAT_SUBAGENT_API_BASE", default=base), cap)
        simple_model = _env("CHAT_SIMPLE_MODEL")
        simple = ModelConfig(simple_model, _key_for(simple_model, "CHAT_SIMPLE_API_KEY", "CHAT_SUBAGENT_API_KEY",
                                                    "CHAT_LLM_API_KEY", "LLM_API_KEY"),
                             _env("CHAT_SIMPLE_API_BASE", default=sub.api_base), cap) if simple_model else None
        review_model = _env("CHAT_REVIEW_MODEL") or sub_model
        review = ModelConfig(review_model, _key_for(review_model, "CHAT_REVIEW_API_KEY", "CHAT_SUBAGENT_API_KEY",
                                                    "CHAT_LLM_API_KEY", "LLM_API_KEY"),
                             _env("CHAT_REVIEW_API_BASE", default=sub.api_base), cap,
                             _env("CHAT_REVIEW_REASONING_EFFORT", default="minimal"))
        return cls(
            main=main, sub=sub, simple=simple, review=review,
            gateway_url=_env("CHAT_GATEWAY_URL", "BUDDY_GATEWAY_URL", default="http://127.0.0.1:8100").rstrip("/"),
            gateway_key=_env("AGENT_API_KEY"),
            orch_url=_env("CHAT_ORCH_URL", "BUDDY_ORCH_URL", default="http://127.0.0.1:8200").rstrip("/"),
            orch_key=_env("ORCH_API_KEY"),
            database_url=_env("CHAT_DATABASE_URL", "DATABASE_URL"),
            api_key=_env("CHAT_AGENT_API_KEY", "ORCH_API_KEY"),
            max_steps=int(_env("CHAT_MAX_STEPS", default="5")),
            max_subagent_steps=int(_env("CHAT_MAX_SUBAGENT_STEPS", default="20")),
            subagent_timeout_s=float(_env("CHAT_SUBAGENT_TIMEOUT_S", default="90")),
            max_parallel_subagents=int(_env("CHAT_MAX_PARALLEL_SUBAGENTS", default="3")),
            card_ttl_days=int(_env("CHAT_CARD_TTL_DAYS", default="7")),
            tool_result_chars=int(_env("CHAT_TOOL_RESULT_CHARS", default="16000")),  # a six-term plan + names ~12k
            recent_turns=int(_env("CHAT_RECENT_TURNS", default="12")),  # 20 before 2026-12-09: earlier tool results ride in the tool note
            timeout_s=float(_env("CHAT_LLM_TIMEOUT_S", "LLM_TIMEOUT_S", default="120")),
            pasted_chars=int(_env("CHAT_PASTED_CHARS", default="12000")),
            grounding_check=_env("CHAT_GROUNDING_CHECK", default="1") != "0",
            last_step_note=_env("CHAT_LAST_STEP_NOTE", default="1") != "0",
            # off by default since 2026-12-09: routing waits for the guard model (4.6 s on gpt-5-mini) before the first
            # call, and gpt-5-mini at low effort answered no faster than gpt-5.4 (7.0 s vs 6.5 s a call); with routing
            # off the guard runs beside the first call. Turn it on only with a simple model that is really faster.
            routing=_env("CHAT_ROUTING", default="0") != "0",
            review_mode=_env("CHAT_REVIEW", default="reads").lower(),
            follow_ups=_env("CHAT_FOLLOW_UPS", default="1") != "0",
            stream=_env("CHAT_STREAM", default="1") != "0",
            prefetch=tuple(x.strip() for x in _env("CHAT_PREFETCH", default="record,plan,plans,week,deadlines,work").split(",")
                           if x.strip()),
        )
