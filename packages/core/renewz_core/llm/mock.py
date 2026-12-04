"""Deterministic provider for local development and CI. CI never calls a real provider."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from renewz_core.llm.gateway import ProviderError, ProviderResponse

Responder = Callable[[str, str, dict[str, Any]], Any]


@dataclass
class MockProvider:
    """Returns scripted responses keyed by purpose.

    A responder may return a dict (serialised to JSON), a raw string (to exercise
    invalid-output handling) or raise `ProviderError` (to exercise fallback).
    """

    responders: dict[str, Responder] = field(default_factory=dict)
    name: str = "mock"
    model_id: str = "mock-1"
    calls: list[tuple[str, str]] = field(default_factory=list)

    def complete(self, *, purpose: str, prompt: str, schema: dict[str, Any]) -> ProviderResponse:
        self.calls.append((purpose, prompt))
        responder = self.responders.get(purpose)
        if responder is None:
            raise ProviderError(f"mock has no responder for purpose {purpose!r}")
        out = responder(purpose, prompt, schema)
        text = out if isinstance(out, str) else json.dumps(out)
        return ProviderResponse(
            text=text, model_id=self.model_id, input_tokens=len(prompt) // 4, output_tokens=len(text) // 4
        )
