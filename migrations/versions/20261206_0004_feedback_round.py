"""feedback round

Part 2 of the startup-readiness assessment (pilot kit v0.6.0 §3): `feedback_round` (one per
evaluation) and its three `feedback_comment` rows (gap, pushback, stretch).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-06 13:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0004'
down_revision: str | None = '0003'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'feedback_round',
        sa.Column('evaluation_id', sa.UUID(), nullable=False),
        sa.Column(
            'status',
            sa.Enum(
                'drafted', 'sent', 'replied', 'processing', 'processed', 'failed', name='feedback_round_status'
            ),
            nullable=False,
        ),
        sa.Column('status_detail', sa.Text(), nullable=True),
        sa.Column('ownership_locked', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('draft_llm_call_id', sa.UUID(), nullable=True),
        sa.Column('drafted_by', sa.UUID(), nullable=False),
        sa.Column('sent_by', sa.UUID(), nullable=True),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('due_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('replied_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('learning_note', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('part1_commit_sha', sa.String(length=40), nullable=False),
        sa.Column('part2_commit_sha', sa.String(length=40), nullable=True),
        sa.Column('part2_object_key', sa.Text(), nullable=True),
        sa.Column('part2_truncated', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('history_rewritten', sa.Boolean(), nullable=True),
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("(status IN ('drafted')) = (sent_at IS NULL)", name='sent_has_timestamp'),
        sa.CheckConstraint('(sent_at IS NULL) = (due_at IS NULL)', name='sent_has_due'),
        sa.ForeignKeyConstraint(['draft_llm_call_id'], ['llm_call.id']),
        sa.ForeignKeyConstraint(['drafted_by'], ['app_user.id']),
        sa.ForeignKeyConstraint(['evaluation_id'], ['evaluation.id']),
        sa.ForeignKeyConstraint(['sent_by'], ['app_user.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('evaluation_id'),
    )
    op.create_table(
        'feedback_comment',
        sa.Column('feedback_round_id', sa.UUID(), nullable=False),
        sa.Column('kind', sa.Enum('gap', 'pushback', 'stretch', name='feedback_comment_kind'), nullable=False),
        sa.Column('body_md', sa.Text(), nullable=False),
        sa.Column('ai_draft_md', sa.Text(), nullable=True),
        sa.Column('expected_note', sa.Text(), server_default='', nullable=False),
        sa.Column('cited_refs', sa.ARRAY(sa.String()), nullable=False),
        sa.Column('reply_md', sa.Text(), nullable=True),
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('length(trim(body_md)) > 0', name='body_required'),
        sa.ForeignKeyConstraint(['feedback_round_id'], ['feedback_round.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('feedback_round_id', 'kind'),
    )
    op.create_index(
        op.f('ix_feedback_comment_feedback_round_id'), 'feedback_comment', ['feedback_round_id'], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_feedback_comment_feedback_round_id'), table_name='feedback_comment')
    op.drop_table('feedback_comment')
    op.drop_table('feedback_round')
    sa.Enum(name='feedback_comment_kind').drop(op.get_bind(), checkfirst=True)
    sa.Enum(name='feedback_round_status').drop(op.get_bind(), checkfirst=True)
