"""Real LLM providers behind the gateway's `Provider` interface.

Both return the model's raw JSON text; the gateway parses and validates it, so a bad
answer gets the same repair-retry-then-fallback treatment whichever provider produced
it. Any API failure (auth, rate limit, timeout, 5xx, refusal, truncation) becomes a
`ProviderError`, which moves the gateway on to the next provider.

Data policy (architecture §7): only providers whose API terms exclude training on
customer data are configured. Only redacted evidence is ever sent (no candidate
name, email or GitHub handle).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import anthropic
import openai

from renewz_core.llm.gateway import ProviderError, ProviderResponse


def _model_for(models: Mapping[str, str], purpose: str) -> str:
    return models.get(purpose) or models["default"]


def _cost_micros(prices: Mapping[str, tuple[float, float]], model: str, tin: int, tout: int) -> int:
    price = prices.get(model)
    if price is None:
        return 0
    return round(tin * price[0] + tout * price[1])  # $/MTok × tokens = micro-dollars


@dataclass
class AnthropicProvider:
    """Claude via the Messages API with structured outputs (`output_config.format`)."""

    api_key: str
    models: Mapping[str, str]
    prices: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    max_tokens: int = 16000
    timeout_s: float = 120.0
    name: str = "anthropic"
    client: Any = None

    def __post_init__(self) -> None:
        if self.client is None:
            # Gateway owns retries across providers; keep one SDK retry for transient blips.
            self.client = anthropic.Anthropic(api_key=self.api_key, timeout=self.timeout_s, max_retries=1)

    def complete(self, *, purpose: str, prompt: str, schema: dict[str, Any]) -> ProviderResponse:
        model = _model_for(self.models, purpose)
        try:
            resp = self.client.messages.create(
                model=model,
                max_tokens=self.max_tokens,
                messages=[{"role": "user", "content": prompt}],
                output_config={
                    "format": {"type": "json_schema", "schema": anthropic.transform_schema(schema)}
                },
            )
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"anthropic HTTP {exc.status_code}: {type(exc).__name__}") from None
        except anthropic.APIConnectionError as exc:
            raise ProviderError(f"anthropic connection error: {type(exc).__name__}") from None
        if resp.stop_reason == "refusal":
            category = getattr(getattr(resp, "stop_details", None), "category", None)
            raise ProviderError(f"anthropic refusal (category={category})")
        if resp.stop_reason == "max_tokens":
            raise ProviderError("anthropic output truncated at max_tokens")
        text = next((b.text for b in resp.content if b.type == "text"), "")
        tin, tout = resp.usage.input_tokens, resp.usage.output_tokens
        return ProviderResponse(
            text=text,
            model_id=resp.model or model,
            input_tokens=tin,
            output_tokens=tout,
            cost_usd_micros=_cost_micros(self.prices, model, tin, tout),
        )


@dataclass
class OpenAIProvider:
    """OpenAI Chat Completions in JSON mode; the schema is stated in the system message."""

    api_key: str
    models: Mapping[str, str]
    prices: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    timeout_s: float = 120.0
    name: str = "openai"
    client: Any = None

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = openai.OpenAI(api_key=self.api_key, timeout=self.timeout_s, max_retries=1)

    def complete(self, *, purpose: str, prompt: str, schema: dict[str, Any]) -> ProviderResponse:
        model = _model_for(self.models, purpose)
        system = (
            "Reply with a single JSON object that validates against this JSON Schema. "
            "No prose, no code fences.\n" + json.dumps(schema)
        )
        try:
            resp = self.client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
            )
        except openai.APIStatusError as exc:
            raise ProviderError(f"openai HTTP {exc.status_code}: {type(exc).__name__}") from None
        except openai.APIConnectionError as exc:
            raise ProviderError(f"openai connection error: {type(exc).__name__}") from None
        choice = resp.choices[0]
        if choice.finish_reason == "length":
            raise ProviderError("openai output truncated")
        if getattr(choice.message, "refusal", None):
            raise ProviderError("openai refusal")
        usage = resp.usage
        tin, tout = (usage.prompt_tokens, usage.completion_tokens) if usage else (0, 0)
        return ProviderResponse(
            text=choice.message.content or "",
            model_id=resp.model or model,
            input_tokens=tin,
            output_tokens=tout,
            cost_usd_micros=_cost_micros(self.prices, model, tin, tout),
        )
