"""startup-readiness dimensions

Framework 2.0.0 scores two observed work behaviours, `ownership` and `learning`, next to the six
technical dimensions. They join the `dimension` enum (first, the order reports use). The
feedback round adds three evidence sources: `feedback_replies`, `revision_diff`, `learning_note`.

The weights check constraint is unchanged: employer weights still cover the six technical
dimensions only.

Downgrade deletes any score, citation or evidence row that uses a new value, then rebuilds
both enum types without them (PostgreSQL cannot drop an enum value in place).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-06 11:10:00
"""
from collections.abc import Sequence

from alembic import op

revision: str = '0003'
down_revision: str | None = '0002'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_DIMENSIONS = (
    'problem_solving', 'product_intelligence', 'ai_leverage', 'technical_judgment', 'execution', 'communication'
)
OLD_SOURCES = (
    'commit_history', 'code', 'tests', 'readme', 'decision_notes', 'ai_usage_log', 'time_log',
    'product_artifacts', 'live_verification', 'followup_answers',
)
NEW_SOURCES = ('feedback_replies', 'revision_diff', 'learning_note')


def upgrade() -> None:
    # ADD VALUE cannot run inside a transaction block that later uses the value; nothing here does.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE dimension ADD VALUE IF NOT EXISTS 'ownership' BEFORE 'problem_solving'")
        op.execute("ALTER TYPE dimension ADD VALUE IF NOT EXISTS 'learning' BEFORE 'problem_solving'")
        for value in NEW_SOURCES:
            op.execute(f"ALTER TYPE evidence_source ADD VALUE IF NOT EXISTS '{value}'")


def _values(values: Sequence[str]) -> str:
    return ', '.join(f"'{v}'" for v in values)


def downgrade() -> None:
    op.execute(
        "DELETE FROM review_override WHERE dimension_score_id IN "
        "(SELECT id FROM dimension_score WHERE dimension IN ('ownership', 'learning'))"
    )
    op.execute(
        "DELETE FROM dimension_evidence WHERE dimension_score_id IN "
        "(SELECT id FROM dimension_score WHERE dimension IN ('ownership', 'learning'))"
    )
    op.execute("DELETE FROM dimension_score WHERE dimension IN ('ownership', 'learning')")
    op.execute(
        "UPDATE live_verification_note SET dimension_tags = "
        "array_remove(array_remove(dimension_tags, 'ownership'), 'learning')"
    )
    op.execute(
        f"DELETE FROM dimension_evidence WHERE evidence_item_id IN "
        f"(SELECT id FROM evidence_item WHERE source IN ({_values(NEW_SOURCES)}))"
    )
    op.execute(f"DELETE FROM evidence_item WHERE source IN ({_values(NEW_SOURCES)})")

    op.execute("ALTER TYPE dimension RENAME TO dimension_old")
    op.execute(f"CREATE TYPE dimension AS ENUM ({_values(OLD_DIMENSIONS)})")
    op.execute(
        "ALTER TABLE dimension_score ALTER COLUMN dimension TYPE dimension USING dimension::text::dimension"
    )
    op.execute(
        "ALTER TABLE live_verification_note "
        "ALTER COLUMN dimension_tags TYPE dimension[] USING dimension_tags::text[]::dimension[]"
    )
    op.execute("DROP TYPE dimension_old")

    op.execute("ALTER TYPE evidence_source RENAME TO evidence_source_old")
    op.execute(f"CREATE TYPE evidence_source AS ENUM ({_values(OLD_SOURCES)})")
    op.execute(
        "ALTER TABLE evidence_item ALTER COLUMN source TYPE evidence_source "
        "USING source::text::evidence_source"
    )
    op.execute("DROP TYPE evidence_source_old")
