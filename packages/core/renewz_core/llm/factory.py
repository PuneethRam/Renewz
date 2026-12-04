"""Build the gateway from settings. Real providers arrive in week 4 (keys via Paperclip connections).

The mock's responders are deterministic heuristics so the local demo runs end to end
without any provider key. They are clearly labelled as mock output in `llm_call`.
"""

from __future__ import annotations

import json
import re
from typing import Any

from renewz_core import DIMENSIONS
from renewz_core.llm.gateway import Gateway, Provider
from renewz_core.llm.mock import MockProvider
from renewz_core.settings import Settings

_KEYWORDS: dict[str, tuple[str, ...]] = {
    "problem_solving": ("debug", "ambigu", "problem", "investigat", "root cause", "trade-off", "tradeoff"),
    "product_intelligence": ("user", "customer", "product", "feature", "ux", "metric", "experiment"),
    "ai_leverage": ("llm", " ai", "ai-", "agent", "prompt", "model", "copilot", "rag", "eval"),
    "technical_judgment": ("architect", "design", "scal", "security", "performance", "database", "api"),
    "execution": ("ship", "deliver", "deploy", "test", "production", "own", "build", "maintain"),
    "communication": ("document", "write", "communicat", "collaborat", "stakeholder", "review", "explain"),
}
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*\S)\s*$")


def _between(text: str, tag: str) -> str:
    match = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.S)
    return match.group(1).strip() if match else ""


def mock_role_config_draft(_purpose: str, prompt: str, _schema: dict[str, Any]) -> dict[str, Any]:
    """Keyword heuristic: bullet lines → dimensions; weights stay at role defaults."""
    jd = _between(prompt, "job_description")
    weights = json.loads(_between(prompt, "default_weights") or "{}")
    lines = [m.group(1) for line in jd.splitlines() if (m := _BULLET.match(line))]
    if not lines:
        lines = [s.strip() for s in re.split(r"(?<=[.!?])\s+", jd) if len(s.strip()) > 20]
    responsibilities = []
    for line in lines[:12]:
        low = f" {line.lower()}"
        dims = [d for d in DIMENSIONS if any(k in low for k in _KEYWORDS[d])][:3] or ["execution"]
        responsibilities.append({"responsibility": line[:300], "dimensions": dims})
    if not responsibilities:
        responsibilities = [
            {"responsibility": "Build and ship product features", "dimensions": ["execution"]}
        ]
    return {
        "responsibilities": responsibilities,
        "weights": weights,
        "subfocus": {},
        "rationale": "Mock draft: role default weights; responsibilities mapped by keyword.",
    }


MOCK_RESPONDERS = {"role_config_draft": mock_role_config_draft}


def build_gateway(settings: Settings) -> Gateway:
    providers: list[Provider] = []
    for name in settings.llm_providers:
        if name == "mock":
            providers.append(MockProvider(responders=dict(MOCK_RESPONDERS)))
        else:
            raise ValueError(f"LLM provider {name!r} is not available yet (Anthropic/OpenAI land in week 4)")
    if not providers:
        raise ValueError("RENEWZ_LLM_PROVIDERS is empty")
    return Gateway(providers=providers)
