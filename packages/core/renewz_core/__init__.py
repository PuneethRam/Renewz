"""Shared domain code for the Renewz API and worker."""

DIMENSIONS: tuple[str, ...] = (
    "problem_solving",
    "product_intelligence",
    "ai_leverage",
    "technical_judgment",
    "execution",
    "communication",
)
"""The six scored dimensions (framework §7). Dimension 7 is deliberately absent."""

PIPELINE_VERSION = "0.1.0"
