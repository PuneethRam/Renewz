from decimal import Decimal

from renewz_core import DIMENSIONS
from renewz_core.content import load_framework
from renewz_core.rules import (
    EvidenceRef,
    FinalScore,
    clamp_confidence,
    high_confidence_allowed,
    validate_weights,
    weighted_index,
)

FW = load_framework("1.0.0")
APE = FW.roles["ai_product_engineer"].default_weights


def test_default_weights_valid():
    assert validate_weights(APE, FW.employer_controls) == []


def test_weight_bounds_and_total():
    assert validate_weights({**APE, "communication": 4, "execution": 26}, FW.employer_controls)
    assert validate_weights({**APE, "communication": 36, "execution": 0}, FW.employer_controls)
    errs = validate_weights({**APE, "communication": 11}, FW.employer_controls)
    assert any("sum" in e for e in errs)


def test_weights_must_cover_exactly_six_dimensions():
    partial = {k: v for k, v in APE.items() if k != "communication"}
    assert any("missing" in e for e in validate_weights(partial, FW.employer_controls))
    assert any("unknown" in e for e in validate_weights({**APE, "work_style": 5}, FW.employer_controls))


def test_llm_confidence_is_capped_at_medium():
    assert clamp_confidence("high", FW.confidence.llm_max) == "medium"
    assert clamp_confidence("low", FW.confidence.llm_max) == "low"


def test_high_confidence_needs_three_items_two_sources_and_tests_or_live():
    rules = FW.confidence
    assert not high_confidence_allowed([EvidenceRef("code")] * 5, rules)
    assert not high_confidence_allowed(
        [EvidenceRef("code"), EvidenceRef("readme"), EvidenceRef("code")], rules
    )
    assert not high_confidence_allowed([EvidenceRef("tests"), EvidenceRef("code")], rules)
    assert high_confidence_allowed([EvidenceRef("tests"), EvidenceRef("code"), EvidenceRef("code")], rules)


def _scores(levels, **overrides):
    out = []
    for dim, lvl in zip(DIMENSIONS, levels, strict=True):
        status, conf = overrides.get(dim, ("scored", "medium"))
        out.append(FinalScore(dim, status, lvl if status == "scored" else None, conf))
    return out


def test_weighted_index_one_decimal():
    # APE weights 15/20/15/20/20/10; levels 3,4,3,3,2,4 -> (45+80+45+60+40+40)/100 = 3.1
    res = weighted_index(_scores([3, 4, 3, 3, 2, 4]), APE, FW.confidence)
    assert res.index == Decimal("3.1") and not res.renormalised and res.flags == ()


def test_insufficient_evidence_renormalises_and_two_weak_dims_flag():
    scores = _scores([3, 4, 3, 3, 2, 4], ai_leverage=("insufficient_evidence", None))
    res = weighted_index(scores, APE, FW.confidence)
    # (45+80+60+40+40)/85 = 3.117... -> 3.1
    assert res.index == Decimal("3.1") and res.renormalised and res.flags == ()
    scores = _scores(
        [3, 4, 3, 3, 2, 4], ai_leverage=("insufficient_evidence", None), communication=("scored", "low")
    )
    assert "incomplete_evidence" in weighted_index(scores, APE, FW.confidence).flags


def test_no_scored_dimensions_gives_no_index():
    scores = [FinalScore(d, "insufficient_evidence", None, None) for d in DIMENSIONS]
    res = weighted_index(scores, APE, FW.confidence)
    assert res.index is None and "incomplete_evidence" in res.flags
