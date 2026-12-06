"""Deterministic framework rules (framework-v1 §4 and §5).

Pure functions so they are trivially unit-tested and shared by API and worker.
There is intentionally no function here that ranks, filters or rejects candidates.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Literal

from renewz_core import DIMENSIONS

if TYPE_CHECKING:
    from renewz_core.content import ConfidenceRules, EmployerControls

Confidence = Literal["low", "medium", "high"]
_CONF_ORDER: dict[str, int] = {"low": 0, "medium": 1, "high": 2}


def validate_weights(weights: Mapping[str, int], controls: EmployerControls) -> list[str]:
    """Return human-readable errors; an empty list means the weights are valid."""
    errors = []
    missing = [d for d in DIMENSIONS if d not in weights]
    extra = [k for k in weights if k not in DIMENSIONS]
    if missing:
        errors.append(f"missing dimensions: {', '.join(missing)}")
    if extra:
        errors.append(f"unknown dimensions: {', '.join(extra)}")
    for dim, w in weights.items():
        if not isinstance(w, int) or isinstance(w, bool):
            errors.append(f"{dim}: weight must be a whole number")
        elif not controls.weight_min <= w <= controls.weight_max:
            errors.append(f"{dim}: weight {w} outside {controls.weight_min}-{controls.weight_max}%")
    if not missing and not extra and sum(weights.values()) != controls.weight_total:
        errors.append(f"weights sum to {sum(weights.values())}, must be {controls.weight_total}")
    return errors


def clamp_confidence(proposed: Confidence, ceiling: Confidence) -> Confidence:
    """LLM proposals are capped (framework §5: LLM-only scores cannot be `high`)."""
    return proposed if _CONF_ORDER[proposed] <= _CONF_ORDER[ceiling] else ceiling


@dataclass(frozen=True)
class EvidenceRef:
    source: str


def high_confidence_allowed(evidence: Iterable[EvidenceRef], rules: ConfidenceRules) -> bool:
    """`high` needs N+ items from M+ source types including live verification or tests."""
    items = list(evidence)
    sources = {e.source for e in items}
    req = rules.high_requires
    return (
        len(items) >= req.min_items
        and len(sources) >= req.min_source_types
        and bool(sources & set(req.one_of_sources))
    )


@dataclass(frozen=True)
class FinalScore:
    dimension: str
    status: Literal["scored", "insufficient_evidence"]
    level: int | None
    confidence: Confidence | None


@dataclass(frozen=True)
class IndexResult:
    index: Decimal | None
    renormalised: bool
    flags: tuple[str, ...]


def weighted_index(
    scores: Iterable[FinalScore], weights: Mapping[str, int], rules: ConfidenceRules
) -> IndexResult:
    """Weighted capability index to one decimal, with insufficient-evidence re-normalisation.

    The index is never shown without the dimension profile; callers must render both.
    Only the six technical dimensions count: readiness scores are never weighted or folded in.
    """
    scores = [s for s in scores if s.dimension in DIMENSIONS]
    scored = [s for s in scores if s.status == "scored" and s.level is not None]
    weak = [s for s in scores if s.status == "insufficient_evidence" or s.confidence == "low"]
    flags: list[str] = []
    renormalised = len(scored) < len(DIMENSIONS)
    if len(weak) >= rules.incomplete_evidence_threshold:
        flags.append("incomplete_evidence")
    if not scored:
        return IndexResult(None, renormalised, tuple(flags))
    total_w = sum(weights[s.dimension] for s in scored)
    raw = sum(Decimal(weights[s.dimension]) * s.level for s in scored) / Decimal(total_w)
    return IndexResult(raw.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP), renormalised, tuple(flags))
