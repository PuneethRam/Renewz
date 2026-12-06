"""live session

Part 3 of the startup-readiness assessment (pilot kit v0.6.0 §5): `live_session` (one per
evaluation) with the locked written Learning proposal, the Step 2 row, the interviewer's structured
notes, and the drafted and locked live (L) levels.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-06 19:20:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0005'
down_revision: str | None = '0004'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'live_session',
        sa.Column('evaluation_id', sa.UUID(), nullable=False),
        sa.Column(
            'status',
            sa.Enum('prepared', 'notes_recorded', 'locked', name='live_session_status'),
            nullable=False,
        ),
        sa.Column('kit_id', sa.String(length=40), nullable=False),
        sa.Column('kit_version', sa.String(length=32), nullable=False),
        sa.Column('kit_sha256', sa.String(length=64), nullable=False),
        sa.Column('learning_locked', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('prepared_by', sa.UUID(), nullable=False),
        sa.Column('step2_row', sa.SmallInteger(), nullable=False),
        sa.Column('step2_rule', sa.SmallInteger(), nullable=False),
        sa.Column('step2_reason', sa.Text(), server_default='', nullable=False),
        sa.Column('step2_source', sa.Enum('ai', 'fallback', 'reviewer', name='step2_source'), nullable=False),
        sa.Column('step2_llm_call_id', sa.UUID(), nullable=True),
        sa.Column('excluded_rows', sa.ARRAY(sa.Integer()), nullable=False),
        sa.Column('notes', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('notes_recorded_by', sa.UUID(), nullable=True),
        sa.Column('notes_recorded_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('l_draft', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('l_locked', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('locked_by', sa.UUID(), nullable=True),
        sa.Column('locked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("(status = 'locked') = (locked_at IS NOT NULL)", name='locked_has_timestamp'),
        sa.CheckConstraint("(status = 'prepared') = (notes IS NULL)", name='notes_after_prepare'),
        sa.CheckConstraint('step2_rule BETWEEN 1 AND 3', name='step2_rule_range'),
        sa.ForeignKeyConstraint(['evaluation_id'], ['evaluation.id']),
        sa.ForeignKeyConstraint(['locked_by'], ['app_user.id']),
        sa.ForeignKeyConstraint(['notes_recorded_by'], ['app_user.id']),
        sa.ForeignKeyConstraint(['prepared_by'], ['app_user.id']),
        sa.ForeignKeyConstraint(['step2_llm_call_id'], ['llm_call.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('evaluation_id'),
    )


def downgrade() -> None:
    op.drop_table('live_session')
    sa.Enum(name='step2_source').drop(op.get_bind(), checkfirst=True)
    sa.Enum(name='live_session_status').drop(op.get_bind(), checkfirst=True)
