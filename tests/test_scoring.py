"""Dimension scoring: citation validation, repair and fallback, confidence cap, honest failure."""

from __future__ import annotations

import json

from renewz_core.content import get_assignment, load_framework
from renewz_core.llm import Gateway, MockProvider, ProviderError
from renewz_core.llm.factory import MOCK_RESPONDERS
from renewz_core.scoring import (
    DIMENSION_SCORE,
    PROPOSAL_FAILED,
    TESTS_NOT_RUN,
    EvidenceView,
    render_evidence,
    score_dimension,
)

FW = load_framework("1.0.0")
ASG = get_assignment("FSE-1", "1.0.0")
EVIDENCE = [
    EvidenceView("E1", "code", "tree:/", "src/booking.py", {"files": 3}),
    EvidenceView("E2", "readme", "README.md", "# Booking", {}),
    EvidenceView("E3", "tests", "tests:summary", "", {"test_files": 1}),
    EvidenceView("E4", "decision_notes", "DECISIONS.md", "Unique constraint plus FOR UPDATE.", {}),
]


def _ok(level=3, refs=("E1", "E4"), confidence="medium", status="scored"):
    return {
        "status": status,
        "level": level,
        "confidence": confidence,
        "evidence": [{"ref": r, "note": "n"} for r in refs],
        "rationale": "r",
        "limitations": "l",
    }


def _score(*providers, dim="technical_judgment"):
    return score_dimension(Gateway(list(providers)), FW, ASG, dim, EVIDENCE)


def test_prompt_carries_versions_rubric_fairness_and_untrusted_wrapper():
    mock = MockProvider({"dimension_score": lambda *_: _ok()})
    _score(mock)
    prompt = mock.calls[0][1]
    assert "<dimension_key>technical_judgment</dimension_key>" in prompt
    assert "Assignment FSE-1@1.0.0" in prompt and "rubric 1.0.0" in prompt and "framework 1.0.0" in prompt
    assert ASG.rubric["technical_judgment"].L3 in prompt
    assert "never English fluency" in prompt
    assert (
        prompt.index("<candidate_evidence>")
        < prompt.index("[E1] source=code")
        < prompt.index("</candidate_evidence>")
    )
    assert DIMENSION_SCORE.version == "1.0.0"


def test_valid_proposal_is_kept_and_confidence_is_capped_at_medium():
    out = _score(MockProvider({"dimension_score": lambda *_: _ok(confidence="high")}))
    assert (out.status, out.level, out.confidence, out.failed) == ("scored", 3, "medium", False)
    assert [c.ref for c in out.citations] == ["E1", "E4"]
    assert out.limitations == f"l {TESTS_NOT_RUN}"


def test_unknown_ref_gets_one_repair_retry():
    answers = iter([_ok(refs=("E99",)), _ok(refs=("E2",))])
    mock = MockProvider({"dimension_score": lambda *_: next(answers)})
    out = _score(mock, dim="communication")
    assert [c.ref for c in out.citations] == ["E2"]
    assert [r.status for r in out.records] == ["invalid_output", "ok"]
    assert "E99" in out.records[0].error and "Your previous answer was invalid" in mock.calls[1][1]
    assert TESTS_NOT_RUN not in out.limitations  # only D4 and D5 carry it


def test_scored_without_citations_is_rejected_then_falls_back_to_next_provider():
    bad = MockProvider({"dimension_score": lambda *_: _ok(refs=())}, name="primary")
    good = MockProvider({"dimension_score": lambda *_: _ok(level=4)}, name="secondary")
    out = _score(bad, good)
    assert out.level == 4
    assert [(r.model_provider, r.status) for r in out.records] == [
        ("primary", "invalid_output"),
        ("primary", "invalid_output"),
        ("secondary", "ok"),
    ]


def test_insufficient_evidence_with_a_level_is_rejected():
    answers = iter(
        [
            _ok(status="insufficient_evidence", level=2),
            _ok(status="insufficient_evidence", level=None, refs=()),
        ]
    )
    out = _score(MockProvider({"dimension_score": lambda *_: next(answers)}))
    assert (out.status, out.level) == ("insufficient_evidence", None)


def test_all_providers_failing_marks_the_dimension_not_guessed():
    def down(*_):
        raise ProviderError("503")

    out = _score(
        MockProvider({"dimension_score": down}), MockProvider({"dimension_score": lambda *_: "not json"})
    )
    assert (out.status, out.level, out.confidence, out.failed) == ("insufficient_evidence", None, "low", True)
    assert out.limitations.startswith(PROPOSAL_FAILED) and TESTS_NOT_RUN in out.limitations
    assert [r.status for r in out.records] == ["error", "invalid_output", "invalid_output"]


def test_evidence_is_prioritised_per_dimension_and_kept_within_budget():
    _, shown = render_evidence("communication", EVIDENCE)
    assert shown == ["E2", "E4", "E1", "E3"]  # readme, decision notes, then the rest
    block, shown = render_evidence("technical_judgment", EVIDENCE, budget=200)
    assert shown[0] == "E1" and len(block) <= 200 and "E2" not in shown


def test_cited_refs_must_be_among_those_shown_not_just_existing():
    big = EvidenceView("E5", "readme", "x", "y" * 50_000, {})  # exists, but over the prompt budget
    answers = iter([_ok(refs=("E5",)), _ok(refs=("E1",))])
    out = score_dimension(
        Gateway([MockProvider({"dimension_score": lambda *_: next(answers)})]),
        FW, ASG, "technical_judgment", [*EVIDENCE, big],
    )  # fmt: skip
    assert "E5" not in out.shown_refs
    assert [c.ref for c in out.citations] == ["E1"]
    assert "E5" in out.records[0].error


def test_mock_scorer_is_labelled_and_never_high():
    out = _score(MockProvider(dict(MOCK_RESPONDERS)), dim="technical_judgment")
    assert out.status == "scored" and out.confidence in ("low", "medium")
    assert "Mock proposal" in out.rationale
    assert json.loads(out.records[0].raw_response)["confidence"] != "high"
