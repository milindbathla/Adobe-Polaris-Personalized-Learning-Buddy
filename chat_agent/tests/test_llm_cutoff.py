"""A finished reply is used as it is, and the model sees which skill a planned course builds without its rule ids.
(The empty-reply retry and the reviewer's effort are the fork's, in chat_agent/llm.py and config.py.)"""
from types import SimpleNamespace

import litellm

from chat_agent.config import ModelConfig
from chat_agent.llm import LiteLLMBackend


def _resp(content, finish):
    return SimpleNamespace(choices=[SimpleNamespace(finish_reason=finish,
                                                    message=SimpleNamespace(content=content, tool_calls=None))])


def _backend():
    return LiteLLMBackend(ModelConfig("openrouter/x", "", "", 2048))


def test_a_finished_reply_is_not_retried(monkeypatch):
    seen = []

    def fake(**kw):
        seen.append(kw["max_tokens"])
        return _resp("ok", "stop")

    monkeypatch.setattr(litellm, "completion", fake)
    assert _backend().complete([{"role": "user", "content": "hi"}], []).text == "ok"
    assert seen == [2048]


def test_the_model_sees_which_skill_a_planned_course_builds_without_its_rule_ids():
    from chat_agent.catalog import slim_traces as _slim_traces
    plan = {"terms": [{"courses": [
        {"code": "CHE200", "reason_trace": {"goal_id": "STREAM_GRADUATION", "gap_skill": "sk_x", "rule_ids": ["SLOT_DC"]}},
        {"code": "CHE201", "reason_trace": {"goal_id": "STREAM_GRADUATION", "rule_ids": ["SLOT_DC"]}}]}]}
    out = _slim_traces(plan)["terms"][0]["courses"]
    assert out[0]["reason_trace"] == {"gap_skill": "sk_x"} and out[1]["reason_trace"] is None
    assert plan["terms"][0]["courses"][0]["reason_trace"]["rule_ids"] == ["SLOT_DC"]  # the input is not changed
