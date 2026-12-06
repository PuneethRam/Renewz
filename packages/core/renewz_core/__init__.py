"""Shared domain code for the Renewz API and worker."""

DIMENSIONS: tuple[str, ...] = (
    "problem_solving",
    "product_intelligence",
    "ai_leverage",
    "technical_judgment",
    "execution",
    "communication",
)
"""The six technical dimensions (framework §7). Employer weights and the weighted index cover these only."""

READINESS_DIMENSIONS: tuple[str, ...] = ("ownership", "learning")
"""Startup-readiness dimensions (framework 2.0.0): observed work behaviours, scored from cited evidence
and approved by a human. Never weighted and never folded into the index. Personality and work-style
traits stay unscored."""

SCORED_DIMENSIONS: tuple[str, ...] = READINESS_DIMENSIONS + DIMENSIONS
"""Every dimension that can carry a score, readiness first (the order reports use)."""

PIPELINE_VERSION = "0.2.0"
