"""Build the gateway from settings: providers in fallback order (e.g. anthropic → openai).

The mock's responders are deterministic heuristics so the local demo runs end to end
without any provider key. They are clearly labelled as mock output in `llm_call`
(provider `mock`, model `mock-1`) and in their rationale text.
"""

from __future__ import annotations

import json
import re
from typing import Any

from renewz_core import DIMENSIONS
from renewz_core.llm.gateway import Gateway, Provider
from renewz_core.llm.mock import MockProvider
from renewz_core.llm.providers import AnthropicProvider, OpenAIProvider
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


# Which evidence sources the mock looks at first for each dimension.
_MOCK_SOURCES: dict[str, tuple[str, ...]] = {
    "problem_solving": ("decision_notes", "tests", "code", "followup_answers"),
    "product_intelligence": ("readme", "decision_notes", "followup_answers"),
    "ai_leverage": ("ai_usage_log", "tests", "decision_notes"),
    "technical_judgment": ("code", "tests", "decision_notes"),
    "execution": ("commit_history", "readme", "tests", "time_log"),
    "communication": ("readme", "decision_notes", "followup_answers"),
    "ownership": ("decision_notes", "followup_answers", "readme", "tests"),
    "learning": ("feedback_replies", "revision_diff", "learning_note"),
}
_EVIDENCE_LINE = re.compile(r"^\[(E\d+)\] source=(\w+)", re.M)
_EVIDENCE_POINTER = re.compile(r"^\[(E\d+)\] source=\w+ pointer=(\S+)", re.M)


def mock_dimension_score(_purpose: str, prompt: str, _schema: dict[str, Any]) -> dict[str, Any]:
    """Cite up to three shown items from the dimension's preferred sources; never `high`."""
    dim = _between(prompt, "dimension_key")
    shown = _EVIDENCE_LINE.findall(prompt)
    wanted = _MOCK_SOURCES.get(dim, ())
    picked = [(ref, src) for src in wanted for ref, s in shown if s == src][:3]
    if not picked:
        return {
            "status": "insufficient_evidence",
            "level": None,
            "confidence": "low",
            "evidence": [],
            "rationale": "Mock proposal: no evidence from this dimension's usual sources.",
            "limitations": "Mock provider; not a model judgement.",
        }
    sources = {src for _, src in picked}
    return {
        "status": "scored",
        "level": 3 if len(picked) >= 3 and len(sources) >= 2 else 2,
        "confidence": "medium" if len(sources) >= 2 else "low",
        "evidence": [{"ref": ref, "note": f"Mock citation of {src} evidence."} for ref, src in picked],
        "rationale": "Mock proposal (deterministic heuristic over evidence sources, not a model judgement).",
        "limitations": "Mock provider; not a model judgement.",
    }


def mock_feedback_comments(_purpose: str, prompt: str, _schema: dict[str, Any]) -> dict[str, Any]:
    """Three comments that cite the first code and decision-note items shown. Clearly mock text."""
    shown = _EVIDENCE_LINE.findall(prompt)

    def first(*sources: str) -> list[str]:
        return [ref for src in sources for ref, s in shown if s == src][:1]

    gap = first("code", "tests", "readme") or [ref for ref, _ in shown[:1]]
    push = first("decision_notes", "followup_answers", "readme") or gap

    def where(refs: list[str]) -> str:
        pointers = dict(_EVIDENCE_POINTER.findall(prompt))
        return ", ".join(f"`{pointers.get(r, 'your submission')}`" for r in refs) or "your submission"

    gap_refs, push_refs = where(gap), where(push)
    comments = [
        (
            "gap",
            f"**1. A gap in the output.** (Mock draft) In {gap_refs}, check how repeated and "
            "inconsistently written rows are counted. Please fix it, and in your reply say what caused it.",
            gap,
            "3: fixes the reported case and names the cause. 5: fixes the cause and related cases.",
        ),
        (
            "pushback",
            f"**2. A pushback.** (Mock draft) You explained a ranking decision in {push_refs}. I'd argue "
            "for weighting by plan, because Enterprise renewals carry most revenue. Do you agree? "
            "Either answer is fine.",
            push,
            "3: a clear position with one reason. 5: weighs both sides with data and a condition.",
        ),
        (
            "stretch",
            "**3. A stretch question.** (Mock draft) Next year the export is 20,000 rows a month from "
            "three tools. What breaks first in your version? Two or three sentences, no code needed.",
            [],
            "3: a specific first failure with a fix. 5: ordered changes plus what to measure.",
        ),
    ]
    return {
        "comments": [
            {"kind": k, "body_md": body, "cited_refs": refs, "expected_note": note}
            for k, body, refs, note in comments
        ]
    }


_ROW_CHOICE = re.compile(r"^- Row (\d+) ", re.M)


def mock_live_step2_row(_purpose: str, prompt: str, _schema: dict[str, Any]) -> dict[str, Any]:
    """Rule 3 with the first allowed default row (19, 31, 24, then 11). Clearly mock text."""
    allowed = [int(n) for n in _ROW_CHOICE.findall(prompt)]
    row = next((r for r in (19, 31, 24, 11) if r in allowed), allowed[0] if allowed else 19)
    return {
        "row": row,
        "rule": 3,
        "reason": "Mock suggestion: the kit's default row for rule 3; output not compared with the key.",
        "cited_refs": [],
    }


def mock_live_readiness_score(_purpose: str, prompt: str, _schema: dict[str, Any]) -> dict[str, Any]:
    """Cite every live note shown (two needed); level 3, never `high`."""
    shown = [ref for ref, src in _EVIDENCE_LINE.findall(prompt) if src == "live_verification"]
    if len(shown) < 2:
        return {
            "status": "insufficient_evidence", "level": None, "confidence": "low", "evidence": [],
            "rationale": "Mock proposal: fewer than two live notes.", "limitations": "Mock provider.",
        }  # fmt: skip
    return {
        "status": "scored",
        "level": 3,
        "confidence": "medium",
        "evidence": [{"ref": ref, "note": "Mock citation of the interviewer's notes."} for ref in shown[:3]],
        "rationale": "Mock live proposal (deterministic, not a model judgement of the notes).",
        "limitations": "Mock provider; not a model judgement.",
    }


MOCK_RESPONDERS = {
    "role_config_draft": mock_role_config_draft,
    "dimension_score": mock_dimension_score,
    "readiness_score": mock_dimension_score,
    "feedback_comments": mock_feedback_comments,
    "live_step2_row": mock_live_step2_row,
    "live_readiness_score": mock_live_readiness_score,
}


def build_gateway(settings: Settings) -> Gateway:
    providers: list[Provider] = []
    for name in settings.llm_providers:
        if name == "mock":
            providers.append(MockProvider(responders=dict(MOCK_RESPONDERS)))
        elif name == "anthropic":
            if settings.anthropic_api_key is None:
                raise ValueError("RENEWZ_ANTHROPIC_API_KEY is required for the anthropic provider")
            providers.append(
                AnthropicProvider(
                    api_key=settings.anthropic_api_key.get_secret_value(),
                    models=settings.anthropic_models,
                    prices=settings.llm_prices_per_mtok,
                    max_tokens=settings.llm_max_output_tokens,
                    timeout_s=settings.llm_timeout_s,
                )
            )
        elif name == "openai":
            if settings.openai_api_key is None:
                raise ValueError("RENEWZ_OPENAI_API_KEY is required for the openai provider")
            providers.append(
                OpenAIProvider(
                    api_key=settings.openai_api_key.get_secret_value(),
                    models=settings.openai_models,
                    prices=settings.llm_prices_per_mtok,
                    timeout_s=settings.llm_timeout_s,
                )
            )
        else:
            raise ValueError(f"unknown LLM provider {name!r} (use mock, anthropic or openai)")
    if not providers:
        raise ValueError("RENEWZ_LLM_PROVIDERS is empty")
    return Gateway(providers=providers)
