"""Real-provider adapters, exercised with fake SDK clients. CI never calls a real provider."""

from __future__ import annotations

from types import SimpleNamespace as NS
from typing import Literal

import anthropic
import httpx2
import openai
import pytest
from pydantic import BaseModel, SecretStr

from renewz_core.llm import Gateway, MockProvider, PromptRef, ProviderError
from renewz_core.llm.factory import build_gateway
from renewz_core.llm.providers import AnthropicProvider, OpenAIProvider
from renewz_core.settings import Settings

SCHEMA = {"type": "object", "properties": {"level": {"type": "integer"}}, "required": ["level"]}
REQ = httpx2.Request("POST", "https://api.test/v1")


class FakeAnthropic:
    def __init__(self, result):
        self.result, self.calls = result, []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _msg(text='{"level": 3}', stop="end_turn", model="claude-opus-5-5"):
    return NS(
        content=[NS(type="text", text=text)],
        stop_reason=stop,
        stop_details=NS(category="cyber") if stop == "refusal" else None,
        model=model,
        usage=NS(input_tokens=1000, output_tokens=200),
    )


def _anthropic(result, **kw):
    client = FakeAnthropic(result)
    models = kw.pop("models", {"default": "claude-opus-5-5", "role_config_draft": "claude-haiku-4-5"})
    prov = AnthropicProvider(
        api_key="unused", models=models, prices={"claude-opus-5-5": (4.0, 20.0)}, client=client
    )
    return prov, client


def test_anthropic_uses_structured_outputs_and_records_cost():
    prov, client = _anthropic(_msg())
    resp = prov.complete(purpose="dimension_score", prompt="hello", schema=SCHEMA)
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["output_config"]["format"]["schema"]["additionalProperties"] is False
    assert call["messages"] == [{"role": "user", "content": "hello"}]
    assert "thinking" not in call and "temperature" not in call
    assert (resp.text, resp.model_id, resp.input_tokens, resp.output_tokens) == (
        '{"level": 3}',
        "claude-opus-5-5",
        1000,
        200,
    )
    assert resp.cost_usd_micros == 1000 * 4 + 200 * 20


def test_anthropic_model_is_chosen_per_purpose():
    prov, client = _anthropic(_msg(model="claude-haiku-4-5"))
    prov.complete(purpose="role_config_draft", prompt="p", schema=SCHEMA)
    assert client.calls[0]["model"] == "claude-haiku-4-5"


@pytest.mark.parametrize(
    "result, message",
    [
        (_msg(stop="refusal"), r"refusal \(category=cyber\)"),
        (_msg(stop="max_tokens"), "truncated"),
        (
            anthropic.RateLimitError("slow down", response=httpx2.Response(429, request=REQ), body=None),
            "HTTP 429",
        ),
        (
            anthropic.InternalServerError("boom", response=httpx2.Response(500, request=REQ), body=None),
            "HTTP 500",
        ),
        (anthropic.APIConnectionError(request=REQ), "connection error"),
    ],
)
def test_anthropic_failures_become_provider_errors(result, message):
    prov, _ = _anthropic(result)
    with pytest.raises(ProviderError, match=message):
        prov.complete(purpose="dimension_score", prompt="p", schema=SCHEMA)


class FakeOpenAI:
    def __init__(self, result):
        self.result, self.calls = result, []
        self.chat = NS(completions=self)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _completion(text='{"level": 2}', finish="stop", refusal=None):
    return NS(
        choices=[NS(finish_reason=finish, message=NS(content=text, refusal=refusal))],
        model="gpt-5",
        usage=NS(prompt_tokens=900, completion_tokens=100),
    )


def test_openai_json_mode_with_schema_in_system_message():
    client = FakeOpenAI(_completion())
    prov = OpenAIProvider(api_key="unused", models={"default": "gpt-5"}, client=client)
    resp = prov.complete(purpose="dimension_score", prompt="hello", schema=SCHEMA)
    call = client.calls[0]
    assert call["model"] == "gpt-5" and call["response_format"] == {"type": "json_object"}
    assert (
        call["messages"][0]["role"] == "system" and '"required": ["level"]' in call["messages"][0]["content"]
    )
    assert call["messages"][1] == {"role": "user", "content": "hello"}
    assert (resp.text, resp.input_tokens, resp.output_tokens, resp.cost_usd_micros) == (
        '{"level": 2}',
        900,
        100,
        0,
    )


@pytest.mark.parametrize(
    "result, message",
    [
        (_completion(finish="length"), "truncated"),
        (_completion(refusal="no"), "refusal"),
        (openai.RateLimitError("slow", response=httpx2.Response(429, request=REQ), body=None), "HTTP 429"),
    ],
)
def test_openai_failures_become_provider_errors(result, message):
    prov = OpenAIProvider(api_key="unused", models={"default": "gpt-5"}, client=FakeOpenAI(result))
    with pytest.raises(ProviderError, match=message):
        prov.complete(purpose="x", prompt="p", schema=SCHEMA)


class Out(BaseModel):
    level: int
    status: Literal["scored"] = "scored"


def test_anthropic_refusal_falls_back_to_openai_and_both_attempts_are_recorded():
    claude, _ = _anthropic(_msg(stop="refusal"))
    gpt = OpenAIProvider(api_key="unused", models={"default": "gpt-5"}, client=FakeOpenAI(_completion()))
    parsed, records = Gateway([claude, gpt]).complete_structured(
        purpose="dimension_score", prompt=PromptRef("p", "1.0.0", "go"), variables={}, output=Out
    )
    assert parsed.level == 2
    assert [(r.model_provider, r.status) for r in records] == [("anthropic", "error"), ("openai", "ok")]


def test_factory_builds_providers_in_order_and_never_leaks_keys():
    s = Settings(llm_providers=["anthropic", "openai", "mock"], anthropic_api_key=SecretStr("a" * 20),
                 openai_api_key=SecretStr("o" * 20))  # fmt: skip
    gw = build_gateway(s)
    assert [p.name for p in gw.providers] == ["anthropic", "openai", "mock"]
    assert isinstance(gw.providers[2], MockProvider)
    assert "a" * 20 not in repr(s) and "o" * 20 not in repr(s)


@pytest.mark.parametrize(
    "providers, match",
    [
        (["anthropic"], "RENEWZ_ANTHROPIC_API_KEY"),
        (["openai"], "RENEWZ_OPENAI_API_KEY"),
        (["gemini"], "unknown"),
        ([], "empty"),
    ],
)
def test_factory_rejects_bad_configuration(providers, match):
    with pytest.raises(ValueError, match=match):
        build_gateway(Settings(llm_providers=providers))
