from typing import Literal

import pytest
from pydantic import BaseModel

from renewz_core.llm import AllProvidersFailed, Gateway, MockProvider, PromptRef, ProviderError

PROMPT = PromptRef("score_dimension", "0.1.0", "Score $dimension using evidence: $evidence")


class Proposal(BaseModel):
    level: int | None
    status: Literal["scored", "insufficient_evidence"]
    evidence_ids: list[str]


def _cites_known(p: Proposal) -> list[str]:
    unknown = [e for e in p.evidence_ids if e not in {"ev1", "ev2"}]
    return [f"unknown evidence ids: {unknown}"] if unknown else []


def _call(gw):
    return gw.complete_structured(
        purpose="score",
        prompt=PROMPT,
        variables={"dimension": "execution", "evidence": "ev1"},
        output=Proposal,
        validate=_cites_known,
    )


def test_valid_output_records_provider_model_and_prompt_version():
    mock = MockProvider({"score": lambda *_: {"level": 3, "status": "scored", "evidence_ids": ["ev1"]}})
    parsed, records = _call(Gateway([mock]))
    assert parsed.level == 3
    (rec,) = records
    assert (rec.model_provider, rec.model_id, rec.prompt_name, rec.prompt_version) == (
        "mock",
        "mock-1",
        "score_dimension",
        "0.1.0",
    )
    assert rec.prompt_sha256 == PROMPT.sha256 and rec.status == "ok"


def test_invalid_citation_triggers_repair_then_fallback_provider():
    bad = MockProvider(
        {"score": lambda *_: {"level": 4, "status": "scored", "evidence_ids": ["made-up"]}},
        name="primary",
        model_id="p-1",
    )
    good = MockProvider(
        {"score": lambda *_: {"level": 3, "status": "scored", "evidence_ids": ["ev2"]}},
        name="secondary",
        model_id="s-1",
    )
    parsed, records = _call(Gateway([bad, good]))
    assert parsed.evidence_ids == ["ev2"]
    assert [(r.model_provider, r.status) for r in records] == [
        ("primary", "invalid_output"),
        ("primary", "invalid_output"),
        ("secondary", "ok"),
    ]
    assert "invalid" in bad.calls[1][1]  # repair prompt explains the problem


def test_provider_error_falls_through_and_all_failures_are_reported():
    def boom(*_):
        raise ProviderError("rate limited")

    gw = Gateway(
        [MockProvider({"score": boom}, name="a"), MockProvider({"score": lambda *_: "not json"}, name="b")]
    )
    with pytest.raises(AllProvidersFailed) as exc:
        _call(gw)
    assert [(r.model_provider, r.status) for r in exc.value.records] == [
        ("a", "error"),
        ("b", "invalid_output"),
        ("b", "invalid_output"),
    ]


def test_fenced_json_is_accepted():
    mock = MockProvider(
        {
            "score": lambda *_: (
                '```json\n{"level": null, "status": "insufficient_evidence", "evidence_ids": []}\n```'
            )
        }
    )
    parsed, _ = _call(Gateway([mock]))
    assert parsed.status == "insufficient_evidence"
