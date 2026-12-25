"""A schema with a free-form object cannot go out as OpenAI strict structured output (the endpoint refuses the whole
request); LiteLLMBackend sends such a call in JSON mode with the schema stated in the system prompt. Found by the S1
simulation: every call whose schema had a dict field failed with 400 on gpt-4o. No network."""
from types import SimpleNamespace

from typing import Any, Optional

from orchestrator.contracts.schemas import GuardLLMOutput, _LLM
from orchestrator.llm.client import LiteLLMBackend, strict_expressible, strict_schema


class FreeForm(_LLM):
    revised: Optional[dict[str, Any]]


def _backend(sent: list):
    be = LiteLLMBackend("openai/gpt-4o", "test-key", None, None, 5.0)
    be.strict = True

    def completion(**kw):
        sent.append(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))],
                               usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1))
    be._l = SimpleNamespace(completion=completion)
    return be


def test_free_form_object_is_not_strict_expressible():
    assert not strict_expressible(strict_schema(FreeForm))
    assert strict_expressible(strict_schema(GuardLLMOutput))


def test_inexpressible_schema_goes_in_json_mode_with_the_schema_in_the_prompt():
    sent: list = []
    be = _backend(sent)
    be.complete("free.form", "SYSTEM", "USER", strict_schema(FreeForm), 0.0)
    kw = sent[-1]
    assert kw["response_format"] == {"type": "json_object"}
    assert "validates against this JSON Schema" in kw["messages"][0]["content"]
    assert kw["max_tokens"] == 2048                      # output cap (ORCH_LLM_MAX_TOKENS default)


def test_expressible_schema_stays_strict():
    sent: list = []
    be = _backend(sent)
    be.complete("guard", "SYSTEM", "USER", strict_schema(GuardLLMOutput), 0.0)
    rf = sent[-1]["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["strict"] is True
    assert sent[-1]["messages"][0]["content"] == "SYSTEM"


def test_strict_schema_is_off_by_default(monkeypatch):
    """D67: no strict json_schema request unless LLM_STRICT_SCHEMA=1 (Velona refused some; one wasted call each)."""
    monkeypatch.delenv("LLM_STRICT_SCHEMA", raising=False)
    sent: list = []
    be = LiteLLMBackend("openai/gpt-4o", "test-key", None, None, 5.0)
    assert be.strict is False
    be._l = SimpleNamespace(completion=lambda **kw: sent.append(kw) or SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1)))
    be.complete("guard", "SYSTEM", "USER", strict_schema(GuardLLMOutput), 0.0)
    assert sent[-1]["response_format"] == {"type": "json_object"}
    assert "validates against this JSON Schema" in sent[-1]["messages"][0]["content"]
