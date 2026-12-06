"""feedback copy and check-ins

Step 4 of the startup-readiness build: `candidate_feedback` (the reviewer's personal feedback for
the candidate's own copy), `hire` (the employer hired the candidate; pins the check-in form) and
`outcome_checkin` (the 30/60/90-day ratings on the readiness behaviours, append-only).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-07 00:30:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0006'
down_revision: str | None = '0005'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _row_columns() -> list[sa.Column]:
    return [
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        'candidate_feedback',
        sa.Column('evaluation_id', sa.UUID(), nullable=False),
        sa.Column('items', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('written_by', sa.UUID(), nullable=False),
        *_row_columns(),
        sa.ForeignKeyConstraint(['evaluation_id'], ['evaluation.id']),
        sa.ForeignKeyConstraint(['written_by'], ['app_user.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('evaluation_id'),
    )
    op.create_table(
        'hire',
        sa.Column('evaluation_id', sa.UUID(), nullable=False),
        sa.Column('started_on', sa.Date(), nullable=False),
        sa.Column('checkin_form_id', sa.String(length=40), nullable=False),
        sa.Column('checkin_form_version', sa.String(length=32), nullable=False),
        sa.Column('recorded_by', sa.UUID(), nullable=False),
        *_row_columns(),
        sa.ForeignKeyConstraint(['evaluation_id'], ['evaluation.id']),
        sa.ForeignKeyConstraint(['recorded_by'], ['app_user.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('evaluation_id'),
    )
    op.create_table(
        'outcome_checkin',
        sa.Column('hire_id', sa.UUID(), nullable=False),
        sa.Column('checkpoint_day', sa.SmallInteger(), nullable=False),
        sa.Column('form_sha256', sa.String(length=64), nullable=False),
        sa.Column('still_in_role', sa.Boolean(), nullable=False),
        sa.Column('ownership_level', sa.SmallInteger(), nullable=True),
        sa.Column('learning_level', sa.SmallInteger(), nullable=True),
        sa.Column('ownership_example', sa.Text(), server_default='', nullable=False),
        sa.Column('learning_example', sa.Text(), server_default='', nullable=False),
        sa.Column('recorded_by', sa.UUID(), nullable=False),
        *_row_columns(),
        sa.CheckConstraint('checkpoint_day > 0', name='checkpoint_day_positive'),
        sa.CheckConstraint('learning_level BETWEEN 1 AND 5', name='learning_level_range'),
        sa.CheckConstraint(
            'still_in_role OR (ownership_level IS NULL AND learning_level IS NULL)', name='levels_only_in_role'
        ),
        sa.CheckConstraint('ownership_level BETWEEN 1 AND 5', name='ownership_level_range'),
        sa.ForeignKeyConstraint(['hire_id'], ['hire.id']),
        sa.ForeignKeyConstraint(['recorded_by'], ['app_user.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('hire_id', 'checkpoint_day'),
    )
    op.create_index(op.f('ix_outcome_checkin_hire_id'), 'outcome_checkin', ['hire_id'], unique=False)
    # Same append-only rule as review_override, consent_record and audit_event (forbid_mutation, 0001).
    op.execute(
        "CREATE TRIGGER outcome_checkin_append_only BEFORE UPDATE OR DELETE ON outcome_checkin "
        "FOR EACH ROW EXECUTE FUNCTION forbid_mutation()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS outcome_checkin_append_only ON outcome_checkin")
    op.drop_index(op.f('ix_outcome_checkin_hire_id'), table_name='outcome_checkin')
    op.drop_table('outcome_checkin')
    op.drop_table('hire')
    op.drop_table('candidate_feedback')
