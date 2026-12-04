"""`complete_structured(...)`: render a versioned prompt, call providers in order, validate output.

Every attempt (including repair retries and fallbacks) yields an `LlmCallRecord`
that the caller persists to `llm_call`, so provider, model and prompt version are
always recorded. Validation failures are never silently papered over.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from string import Template
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError


@dataclass(frozen=True)
class PromptRef:
    name: str
    version: str
    template: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.template.encode()).hexdigest()

    def render(self, variables: dict[str, str]) -> str:
        return Template(self.template).substitute(variables)


@dataclass(frozen=True)
class ProviderResponse:
    text: str
    model_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd_micros: int = 0


class ProviderError(Exception):
    pass


class Provider(Protocol):
    name: str

    def complete(self, *, purpose: str, prompt: str, schema: dict[str, Any]) -> ProviderResponse: ...


@dataclass
class LlmCallRecord:
    purpose: str
    model_provider: str
    model_id: str
    prompt_name: str
    prompt_version: str
    prompt_sha256: str
    status: str  # ok | invalid_output | error
    latency_ms: int
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd_micros: int = 0
    raw_response: str | None = None
    error: str | None = None


class AllProvidersFailed(Exception):
    def __init__(self, records: list[LlmCallRecord]):
        super().__init__("all LLM providers failed or returned invalid output")
        self.records = records


@dataclass
class Gateway:
    providers: Sequence[Provider]
    repair_retries: int = 1
    clock: Callable[[], float] = field(default=time.monotonic)

    def complete_structured[T: BaseModel](
        self,
        *,
        purpose: str,
        prompt: PromptRef,
        variables: dict[str, str],
        output: type[T],
        validate: Callable[[T], list[str]] | None = None,
    ) -> tuple[T, list[LlmCallRecord]]:
        """Return the first valid parsed output plus a record for every attempt."""
        rendered = prompt.render(variables)
        schema = output.model_json_schema()
        records: list[LlmCallRecord] = []
        for provider in self.providers:
            text = rendered
            for _attempt in range(1 + self.repair_retries):
                start = self.clock()
                base = dict(
                    purpose=purpose,
                    model_provider=provider.name,
                    prompt_name=prompt.name,
                    prompt_version=prompt.version,
                    prompt_sha256=prompt.sha256,
                )
                try:
                    resp = provider.complete(purpose=purpose, prompt=text, schema=schema)
                except ProviderError as exc:
                    records.append(
                        LlmCallRecord(
                            **base,
                            model_id="unknown",
                            status="error",
                            latency_ms=self._ms(start),
                            error=str(exc),
                        )
                    )
                    break  # provider unavailable: move to the next provider
                rec = LlmCallRecord(
                    **base,
                    model_id=resp.model_id,
                    status="ok",
                    latency_ms=self._ms(start),
                    input_tokens=resp.input_tokens,
                    output_tokens=resp.output_tokens,
                    cost_usd_micros=resp.cost_usd_micros,
                    raw_response=resp.text,
                )
                records.append(rec)
                problems = self._problems(resp.text, output, validate)
                if isinstance(problems, BaseModel):
                    return problems, records
                rec.status, rec.error = "invalid_output", "; ".join(problems)
                text = (
                    f"{rendered}\n\nYour previous answer was invalid: {rec.error}\n"
                    "Return only JSON that matches the schema."
                )
        raise AllProvidersFailed(records)

    @staticmethod
    def _problems[T: BaseModel](
        text: str, output: type[T], validate: Callable[[T], list[str]] | None
    ) -> T | list[str]:
        try:
            parsed = output.model_validate(json.loads(_strip_fences(text)))
        except (json.JSONDecodeError, ValidationError) as exc:
            return [f"schema: {exc}".splitlines()[0][:300]]
        errors = validate(parsed) if validate else []
        return errors or parsed

    def _ms(self, start: float) -> int:
        return int((self.clock() - start) * 1000)


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        t = t.rsplit("```", 1)[0]
    return t
