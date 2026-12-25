"""Bugs the startup -> UPSC four-year simulation (simulation/journey_upsc.py, run UPSC_LOCAL_3) found, each pinned by
an offline test. No network: the LLM is the offline harness or a stub."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from orchestrator.llm.client import LiteLLMBackend


# ---------------------------------------------------------------------------------------------- F2 strict 400
class BadRequestError(Exception):
    status_code = 400


def _backend(sent: list, fail_strict: bool):
    be = LiteLLMBackend("openai/openai/gpt-5.4", "test-key", "https://example.invalid/v1", None, 5.0)
    be.strict = True

    def completion(**kw):
        sent.append(kw)
        if fail_strict and kw["response_format"].get("type") == "json_schema":
            raise BadRequestError("The model could not process this request.")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))],
                               usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1))
    be._l = SimpleNamespace(completion=completion, BadRequestError=BadRequestError)
    return be


_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["a"],
           "properties": {"a": {"type": "string"}}}


def test_a_strict_schema_the_provider_refuses_is_retried_in_json_mode():
    """Velona's gpt-5.4 refused the WHAT_IF slot schema in strict mode (HTTP 400) although strict_expressible
    accepted it; the slot fill failed twice and the turn degraded."""
    sent: list = []
    be = _backend(sent, fail_strict=True)
    text, _, _ = be.complete("dm.parse", "SYSTEM", "USER", _SCHEMA, 0.0)
    assert text == "{}"
    assert [k["response_format"]["type"] for k in sent] == ["json_schema", "json_object"]
    assert "validates against this JSON Schema" in sent[-1]["messages"][0]["content"]
    # the refusal is remembered for this call name: the next call goes straight to JSON mode
    be.complete("dm.parse", "SYSTEM", "USER", _SCHEMA, 0.0)
    assert sent[-1]["response_format"]["type"] == "json_object" and len(sent) == 3


def test_a_strict_call_that_succeeds_is_not_retried():
    sent: list = []
    be = _backend(sent, fail_strict=False)
    be.complete("guard", "SYSTEM", "USER", _SCHEMA, 0.0)
    assert len(sent) == 1 and sent[0]["response_format"]["type"] == "json_schema"


def test_other_errors_are_not_swallowed():
    be = LiteLLMBackend("openai/x", "k", None, None, 5.0)
    be.strict = True

    def completion(**kw):
        raise TimeoutError("slow")
    be._l = SimpleNamespace(completion=completion, BadRequestError=BadRequestError)
    with pytest.raises(TimeoutError):
        be.complete("guard", "S", "U", _SCHEMA, 0.0)


# ---------------------------------------------------------------------------------------------- F3 embeddings
def test_a_local_embedding_model_goes_to_the_embedding_endpoint_not_the_chat_one(monkeypatch):
    """Semantic memory embedded with the chat api_base and key: an ollama/ model was sent to the chat provider."""
    monkeypatch.setenv("EMBEDDING_API_BASE", "http://localhost:11434")
    calls: list = []
    be = LiteLLMBackend("openai/openai/gpt-5.4", "chat-key", "https://chat.example/v1", "ollama/nomic-embed-text", 5.0)
    be._l = SimpleNamespace(embedding=lambda **kw: calls.append(kw) or SimpleNamespace(data=[{"embedding": [0.1]}]))
    assert be.embed(["hello"]) == [[0.1]]
    kw = calls[-1]
    assert kw["api_base"] == "http://localhost:11434" and "api_key" not in kw
    assert "reasoning_effort" not in kw and "max_tokens" not in kw


def test_a_hosted_embedding_model_uses_its_own_base_when_set(monkeypatch):
    monkeypatch.setenv("EMBEDDING_API_BASE", "https://emb.example/v1")
    monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)
    calls: list = []
    be = LiteLLMBackend("openai/gpt-x", "chat-key", "https://chat.example/v1", "openai/text-embedding-ada-002", 5.0)
    be._l = SimpleNamespace(embedding=lambda **kw: calls.append(kw) or SimpleNamespace(data=[{"embedding": [0.2]}]))
    be.embed(["x"])
    assert calls[-1]["api_base"] == "https://emb.example/v1" and calls[-1]["api_key"] == "chat-key"


def test_without_an_embedding_base_a_hosted_model_keeps_the_chat_provider(monkeypatch):
    monkeypatch.delenv("EMBEDDING_API_BASE", raising=False)
    monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)
    calls: list = []
    be = LiteLLMBackend("openai/gpt-x", "chat-key", "https://chat.example/v1", "openai/text-embedding-ada-002", 5.0)
    be._l = SimpleNamespace(embedding=lambda **kw: calls.append(kw) or SimpleNamespace(data=[{"embedding": [0.3]}]))
    be.embed(["x"])
    assert calls[-1]["api_base"] == "https://chat.example/v1"


def test_the_configured_openai_embedding_model_uses_its_own_key_endpoint_and_size(monkeypatch):
    """D61: the stored vectors are openai/text-embedding-3-small at 768 dimensions, queried through OpenRouter with
    EMBEDDING_API_KEY, while chat may run on another provider (Velona) with another key."""
    monkeypatch.delenv("EMBEDDING_API_BASE", raising=False)
    monkeypatch.setenv("EMBEDDING_API_KEY", "emb-key")
    calls: list = []
    be = LiteLLMBackend("openai/openai/gpt-5.4", "chat-key", "https://velona.example/v1", "openai/text-embedding-3-small",
                        5.0)
    be._l = SimpleNamespace(embedding=lambda **kw: calls.append(kw) or SimpleNamespace(data=[{"embedding": [0.4]}]))
    be.embed(["x"])
    kw = calls[-1]
    assert kw["model"] == "openai/openai/text-embedding-3-small"      # the OpenRouter spelling for LiteLLM
    assert kw["api_key"] == "emb-key" and kw["api_base"] == "https://openrouter.ai/api/v1"
    assert kw["dimensions"] == 768


