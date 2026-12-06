"""PostgreSQL data model (architecture §5).

Deliberate absences, enforced by tests: no reject status, no score cut-off column,
no ranking/percentile column, and no Dimension 7 value in the dimension enum.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from renewz_core import DIMENSIONS, SCORED_DIMENSIONS


def _enum(name: str, *values: str) -> Enum:
    return Enum(*values, name=name)


DimensionEnum = _enum("dimension", *SCORED_DIMENSIONS)
ConfidenceEnum = _enum("confidence", "low", "medium", "high")
ScoreStatusEnum = _enum("score_status", "scored", "insufficient_evidence")
RoleKeyEnum = _enum("role_key", "ai_product_engineer", "full_stack_engineer")
EvidenceSourceEnum = _enum(
    "evidence_source",
    "commit_history",
    "code",
    "tests",
    "readme",
    "decision_notes",
    "ai_usage_log",
    "time_log",
    "product_artifacts",
    "live_verification",
    "followup_answers",
    "feedback_replies",
    "revision_diff",
    "learning_note",
)


class Base(DeclarativeBase):
    pass


class _Row:
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


def _fk(
    target: str, *, nullable: bool = False, index: bool = True, use_alter: bool = False
) -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), ForeignKey(target, use_alter=use_alter), nullable=nullable, index=index
    )


_W = [f"(weights->>'{d}')::int" for d in DIMENSIONS]
WEIGHTS_CHECK = (
    f"weights ?& array[{', '.join(repr(d) for d in DIMENSIONS)}] AND "
    + " AND ".join(f"{w} BETWEEN 5 AND 35" for w in _W)
    + f" AND {' + '.join(_W)} = 100"
)


# ---------------------------------------------------------------- 5.1 content (immutable)


class FrameworkVersion(_Row, Base):
    __tablename__ = "framework_version"
    version: Mapped[str] = mapped_column(String(32), unique=True)
    content: Mapped[dict] = mapped_column(JSONB)
    sha256: Mapped[str] = mapped_column(String(64))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Assignment(_Row, Base):
    __tablename__ = "assignment"
    code: Mapped[str] = mapped_column(String(16), unique=True)
    role_key: Mapped[str] = mapped_column(RoleKeyEnum)
    title: Mapped[str] = mapped_column(Text)


class AssignmentVersion(_Row, Base):
    __tablename__ = "assignment_version"
    __table_args__ = (UniqueConstraint("assignment_id", "version"),)
    assignment_id: Mapped[uuid.UUID] = _fk("assignment.id")
    version: Mapped[str] = mapped_column(String(32))
    framework_version_id: Mapped[uuid.UUID] = _fk("framework_version.id")
    time_box_minutes: Mapped[int] = mapped_column(
        Integer, CheckConstraint("time_box_minutes BETWEEN 1 AND 240")
    )
    primary_signals: Mapped[list[str]] = mapped_column(ARRAY(String))
    brief_md: Mapped[str] = mapped_column(Text)
    verification: Mapped[dict] = mapped_column(JSONB)
    starter_asset_key: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    assignment: Mapped[Assignment] = relationship()


class RubricVersion(_Row, Base):
    __tablename__ = "rubric_version"
    __table_args__ = (UniqueConstraint("assignment_version_id", "version"),)
    assignment_version_id: Mapped[uuid.UUID] = _fk("assignment_version.id")
    version: Mapped[str] = mapped_column(String(32))
    content: Mapped[dict] = mapped_column(JSONB)


class FollowupQuestion(_Row, Base):
    __tablename__ = "followup_question"
    __table_args__ = (UniqueConstraint("assignment_version_id", "ordinal"),)
    assignment_version_id: Mapped[uuid.UUID] = _fk("assignment_version.id")
    ordinal: Mapped[int] = mapped_column(SmallInteger)
    text: Mapped[str] = mapped_column(Text)


class PromptVersion(_Row, Base):
    __tablename__ = "prompt_version"
    __table_args__ = (UniqueConstraint("name", "version"),)
    name: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(32))
    template: Mapped[str] = mapped_column(Text)
    output_schema: Mapped[dict] = mapped_column(JSONB)
    sha256: Mapped[str] = mapped_column(String(64))


# ---------------------------------------------------------------- 5.2 employer side


class Org(_Row, Base):
    __tablename__ = "org"
    name: Mapped[str] = mapped_column(Text)
    is_staff: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class AppUser(_Row, Base):
    __tablename__ = "app_user"
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(Text)
    auth_provider_id: Mapped[str | None] = mapped_column(Text)


class OrgMembership(_Row, Base):
    __tablename__ = "org_membership"
    __table_args__ = (UniqueConstraint("org_id", "user_id"),)
    org_id: Mapped[uuid.UUID] = _fk("org.id")
    user_id: Mapped[uuid.UUID] = _fk("app_user.id")
    role: Mapped[str] = mapped_column(_enum("member_role", "employer_admin", "employer_viewer", "reviewer"))


class JobRole(_Row, Base):
    __tablename__ = "job_role"
    org_id: Mapped[uuid.UUID] = _fk("org.id")
    title: Mapped[str] = mapped_column(Text)
    role_key: Mapped[str] = mapped_column(RoleKeyEnum)
    jd_text: Mapped[str] = mapped_column(Text)


class RoleConfigVersion(_Row, Base):
    """Employer weights snapshot. Locked on first invite; later edits create version+1."""

    __tablename__ = "role_config_version"
    __table_args__ = (
        UniqueConstraint("job_role_id", "version"),
        CheckConstraint("(status = 'locked') = (locked_at IS NOT NULL)", name="locked_has_timestamp"),
        CheckConstraint(WEIGHTS_CHECK, name="weights_valid"),
    )
    job_role_id: Mapped[uuid.UUID] = _fk("job_role.id")
    version: Mapped[int] = mapped_column(Integer)
    framework_version_id: Mapped[uuid.UUID] = _fk("framework_version.id")
    weights: Mapped[dict] = mapped_column(JSONB)
    subfocus: Mapped[dict] = mapped_column(JSONB, default=dict)
    responsibility_map: Mapped[list] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(_enum("role_config_status", "draft", "locked"), default="draft")
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    draft_llm_call_id: Mapped[uuid.UUID | None] = _fk(
        "llm_call.id", nullable=True, index=False, use_alter=True
    )


class RoleAssignment(_Row, Base):
    __tablename__ = "role_assignment"
    role_config_version_id: Mapped[uuid.UUID] = _fk("role_config_version.id")
    assignment_version_id: Mapped[uuid.UUID] = _fk("assignment_version.id")
    rubric_version_id: Mapped[uuid.UUID] = _fk("rubric_version.id")
    followup_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)))
    selection_rationale: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------- 5.3 candidate side


class Candidate(_Row, Base):
    """Identity data. Never sent to an LLM; hidden from reviewers until scoring is locked."""

    __tablename__ = "candidate"
    org_id: Mapped[uuid.UUID] = _fk("org.id")
    display_name: Mapped[str] = mapped_column(Text)
    email: Mapped[str] = mapped_column(String(320))


class Invitation(_Row, Base):
    __tablename__ = "invitation"
    candidate_id: Mapped[uuid.UUID] = _fk("candidate.id")
    role_assignment_id: Mapped[uuid.UUID] = _fk("role_assignment.id")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Workflow states only. There is no reject state by design.
    status: Mapped[str] = mapped_column(
        _enum("invitation_status", "invited", "started", "submitted", "withdrawn", "expired"),
        default="invited",
    )


class ConsentRecord(_Row, Base):
    """Append-only (trigger in migration)."""

    __tablename__ = "consent_record"
    invitation_id: Mapped[uuid.UUID] = _fk("invitation.id")
    purpose: Mapped[str] = mapped_column(
        _enum("consent_purpose", "assessment", "fairness_selfid", "retention")
    )
    granted: Mapped[bool] = mapped_column(Boolean)
    notice_version: Mapped[str] = mapped_column(String(32))


class Submission(_Row, Base):
    __tablename__ = "submission"
    invitation_id: Mapped[uuid.UUID] = _fk("invitation.id")
    repo_url: Mapped[str] = mapped_column(Text)
    repo_commit_sha: Mapped[str | None] = mapped_column(String(40))
    writeup_md: Mapped[str] = mapped_column(Text)
    followup_answers: Mapped[dict] = mapped_column(JSONB, default=dict)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- 5.4 evaluation


class RepoSnapshot(_Row, Base):
    __tablename__ = "repo_snapshot"
    submission_id: Mapped[uuid.UUID] = _fk("submission.id")
    commit_sha: Mapped[str] = mapped_column(String(40))
    object_key: Mapped[str] = mapped_column(Text)
    bytes: Mapped[int] = mapped_column(BigInteger)
    file_count: Mapped[int] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    default_branch: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Commit metadata from the GitHub API, without author names or emails.
    commits: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")


class EvidenceItem(_Row, Base):
    """Deterministic extraction output. `ref` (E1, E2, …) is what the LLM must cite."""

    __tablename__ = "evidence_item"
    __table_args__ = (UniqueConstraint("evaluation_id", "ref"),)
    submission_id: Mapped[uuid.UUID] = _fk("submission.id")
    evaluation_id: Mapped[uuid.UUID] = _fk("evaluation.id")
    ref: Mapped[str] = mapped_column(String(8))
    source: Mapped[str] = mapped_column(EvidenceSourceEnum)
    pointer: Mapped[str] = mapped_column(Text)
    excerpt: Mapped[str] = mapped_column(Text, default="")
    features: Mapped[dict] = mapped_column(JSONB, default=dict)


class Evaluation(_Row, Base):
    """Framework §7 data contract: every version column is NOT NULL."""

    __tablename__ = "evaluation"
    __table_args__ = (UniqueConstraint("submission_id", "pipeline_version"),)
    submission_id: Mapped[uuid.UUID] = _fk("submission.id")
    framework_version: Mapped[str] = mapped_column(String(32))
    role_config_id: Mapped[uuid.UUID] = _fk("role_config_version.id")
    role_config_version: Mapped[int] = mapped_column(Integer)
    assignment_id: Mapped[str] = mapped_column(String(16))
    assignment_version: Mapped[str] = mapped_column(String(32))
    rubric_version: Mapped[str] = mapped_column(String(32))
    pipeline_version: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(
        _enum(
            "evaluation_status",
            "queued",
            "extracting",
            "scoring",
            "proposed",
            "in_review",
            "approved",
            "released",
            "failed",
        ),
        default="queued",
    )
    status_detail: Mapped[str | None] = mapped_column(Text)
    report_flags: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    weighted_index: Mapped[Decimal | None] = mapped_column(Numeric(2, 1))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LlmCall(_Row, Base):
    """One row per provider call, including retries and fallbacks."""

    __tablename__ = "llm_call"
    evaluation_id: Mapped[uuid.UUID | None] = _fk("evaluation.id", nullable=True)
    purpose: Mapped[str] = mapped_column(String(64))
    model_provider: Mapped[str] = mapped_column(String(32))
    model_id: Mapped[str] = mapped_column(String(128))
    prompt_name: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(32))
    prompt_sha256: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    raw_response_key: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(_enum("llm_call_status", "ok", "invalid_output", "error"))
    error: Mapped[str | None] = mapped_column(Text)


class DimensionScore(_Row, Base):
    __tablename__ = "dimension_score"
    __table_args__ = (
        UniqueConstraint("evaluation_id", "dimension"),
        CheckConstraint("proposed_level BETWEEN 1 AND 5", name="proposed_level_range"),
        CheckConstraint("final_level BETWEEN 1 AND 5", name="final_level_range"),
        CheckConstraint(
            "(proposed_status = 'scored') = (proposed_level IS NOT NULL)",
            name="proposed_level_matches_status",
        ),
        # LLM proposals are capped at medium (framework §5).
        CheckConstraint("proposed_confidence <> 'high'", name="llm_confidence_cap"),
    )
    evaluation_id: Mapped[uuid.UUID] = _fk("evaluation.id")
    dimension: Mapped[str] = mapped_column(DimensionEnum)
    proposed_level: Mapped[int | None] = mapped_column(SmallInteger)
    proposed_status: Mapped[str] = mapped_column(ScoreStatusEnum)
    proposed_confidence: Mapped[str] = mapped_column(ConfidenceEnum)
    proposed_rationale: Mapped[str] = mapped_column(Text, default="", server_default="")
    limitations: Mapped[str] = mapped_column(Text, default="")
    llm_call_id: Mapped[uuid.UUID | None] = _fk("llm_call.id", nullable=True, index=False)
    final_level: Mapped[int | None] = mapped_column(SmallInteger)
    final_status: Mapped[str | None] = mapped_column(ScoreStatusEnum)
    final_confidence: Mapped[str | None] = mapped_column(ConfidenceEnum)
    decision: Mapped[str] = mapped_column(
        _enum("review_decision", "pending", "approved", "overridden"), default="pending"
    )


class DimensionEvidence(_Row, Base):
    __tablename__ = "dimension_evidence"
    __table_args__ = (UniqueConstraint("dimension_score_id", "evidence_item_id"),)
    dimension_score_id: Mapped[uuid.UUID] = _fk("dimension_score.id")
    evidence_item_id: Mapped[uuid.UUID] = _fk("evidence_item.id")
    note: Mapped[str] = mapped_column(Text, default="")
    origin: Mapped[str] = mapped_column(_enum("evidence_origin", "llm", "reviewer"))


class ReviewOverride(_Row, Base):
    """Append-only (trigger in migration). A reason is mandatory."""

    __tablename__ = "review_override"
    __table_args__ = (CheckConstraint("length(trim(reason)) > 0", name="reason_required"),)
    dimension_score_id: Mapped[uuid.UUID] = _fk("dimension_score.id")
    reviewer_id: Mapped[uuid.UUID] = _fk("app_user.id")
    field: Mapped[str] = mapped_column(String(32))
    from_value: Mapped[str | None] = mapped_column(Text)
    to_value: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)


class Review(_Row, Base):
    __tablename__ = "review"
    evaluation_id: Mapped[uuid.UUID] = _fk("evaluation.id")
    reviewer_id: Mapped[uuid.UUID] = _fk("app_user.id")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    identity_revealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LiveVerificationNote(_Row, Base):
    """Structured interviewer notes. No recordings are stored or analysed."""

    __tablename__ = "live_verification_note"
    __table_args__ = (CheckConstraint("observed_level BETWEEN 1 AND 5", name="observed_level_range"),)
    evaluation_id: Mapped[uuid.UUID] = _fk("evaluation.id")
    segment: Mapped[str] = mapped_column(_enum("live_segment", "explain", "change", "debug", "defend"))
    question: Mapped[str] = mapped_column(Text)
    answer_summary: Mapped[str] = mapped_column(Text)
    evidence_pointer: Mapped[str | None] = mapped_column(Text)
    hints: Mapped[str | None] = mapped_column(Text)
    dimension_tags: Mapped[list[str]] = mapped_column(ARRAY(DimensionEnum), default=list)
    observed_level: Mapped[int | None] = mapped_column(SmallInteger)


class FeedbackRound(_Row, Base):
    """Part 2 of the startup-readiness assessment: three review comments and the candidate's reply.

    Drafting locks the written-work Ownership proposal (`ownership_locked`) before any comment
    exists, so the comments cannot colour it. The Part 2 commit is pinned once, read as a
    tarball and diffed statically against the Part 1 snapshot; candidate code is never run.
    `replied_at` is kept for the audit trail only and is never shown to scoring.
    """

    __tablename__ = "feedback_round"
    __table_args__ = (
        CheckConstraint("(status IN ('drafted')) = (sent_at IS NULL)", name="sent_has_timestamp"),
        CheckConstraint("(sent_at IS NULL) = (due_at IS NULL)", name="sent_has_due"),
    )
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evaluation.id"), unique=True
    )
    status: Mapped[str] = mapped_column(
        _enum("feedback_round_status", "drafted", "sent", "replied", "processing", "processed", "failed"),
        default="drafted",
    )
    status_detail: Mapped[str | None] = mapped_column(Text)
    ownership_locked: Mapped[dict] = mapped_column(JSONB)
    draft_llm_call_id: Mapped[uuid.UUID | None] = _fk("llm_call.id", nullable=True, index=False)
    drafted_by: Mapped[uuid.UUID] = _fk("app_user.id", index=False)
    sent_by: Mapped[uuid.UUID | None] = _fk("app_user.id", nullable=True, index=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    learning_note: Mapped[dict | None] = mapped_column(JSONB)
    part1_commit_sha: Mapped[str] = mapped_column(String(40))
    part2_commit_sha: Mapped[str | None] = mapped_column(String(40))
    part2_object_key: Mapped[str | None] = mapped_column(Text)
    part2_truncated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    history_rewritten: Mapped[bool | None] = mapped_column(Boolean)


class FeedbackComment(_Row, Base):
    """One of the three comments: R1 a real gap, R2 a pushback, R3 a stretch question."""

    __tablename__ = "feedback_comment"
    __table_args__ = (
        UniqueConstraint("feedback_round_id", "kind"),
        CheckConstraint("length(trim(body_md)) > 0", name="body_required"),
    )
    feedback_round_id: Mapped[uuid.UUID] = _fk("feedback_round.id")
    kind: Mapped[str] = mapped_column(_enum("feedback_comment_kind", "gap", "pushback", "stretch"))
    body_md: Mapped[str] = mapped_column(Text)
    ai_draft_md: Mapped[str | None] = mapped_column(Text)
    # Private to reviewers: what a 3 and a 5 reply would look like, written before sending.
    expected_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    cited_refs: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    reply_md: Mapped[str | None] = mapped_column(Text)


class LiveSession(_Row, Base):
    """Part 3 of the startup-readiness assessment: the structured 30-minute live session.

    Order (pilot kit v0.6.0 §4): preparing locks the written-work Learning proposal
    (`learning_locked`) and fixes the Step 2 row; the interviewer's structured notes become
    LS1–LS4 `live_verification` evidence; the AI drafts the live (L) levels from those notes only;
    locking (`l_locked`) makes L the readiness proposal. A final readiness score is L moved by at
    most one level with cited written evidence. Nothing is recorded; only notes are stored.
    """

    __tablename__ = "live_session"
    __table_args__ = (
        CheckConstraint("step2_rule BETWEEN 1 AND 3", name="step2_rule_range"),
        CheckConstraint("(status = 'prepared') = (notes IS NULL)", name="notes_after_prepare"),
        CheckConstraint("(status = 'locked') = (locked_at IS NOT NULL)", name="locked_has_timestamp"),
    )
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evaluation.id"), unique=True
    )
    status: Mapped[str] = mapped_column(
        _enum("live_session_status", "prepared", "notes_recorded", "locked"), default="prepared"
    )
    kit_id: Mapped[str] = mapped_column(String(40))
    kit_version: Mapped[str] = mapped_column(String(32))
    kit_sha256: Mapped[str] = mapped_column(String(64))
    learning_locked: Mapped[dict] = mapped_column(JSONB)
    prepared_by: Mapped[uuid.UUID] = _fk("app_user.id", index=False)
    step2_row: Mapped[int] = mapped_column(SmallInteger)
    step2_rule: Mapped[int] = mapped_column(SmallInteger)
    step2_reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    step2_source: Mapped[str] = mapped_column(_enum("step2_source", "ai", "fallback", "reviewer"))
    step2_llm_call_id: Mapped[uuid.UUID | None] = _fk("llm_call.id", nullable=True, index=False)
    excluded_rows: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=list)
    notes: Mapped[dict | None] = mapped_column(JSONB)
    notes_recorded_by: Mapped[uuid.UUID | None] = _fk("app_user.id", nullable=True, index=False)
    notes_recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    l_draft: Mapped[dict | None] = mapped_column(JSONB)
    l_locked: Mapped[dict | None] = mapped_column(JSONB)
    locked_by: Mapped[uuid.UUID | None] = _fk("app_user.id", nullable=True, index=False)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CandidateFeedback(_Row, Base):
    """The reviewer's personal feedback for the candidate's own copy of their results.

    One "did well" and one "work on next" per readiness dimension, written by a person (no AI draft).
    Editable until the report is released; the candidate sees it with their released report.
    """

    __tablename__ = "candidate_feedback"
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evaluation.id"), unique=True
    )
    items: Mapped[dict] = mapped_column(JSONB)
    written_by: Mapped[uuid.UUID] = _fk("app_user.id", index=False)


class Hire(_Row, Base):
    """The employer hired this candidate. Opens the 30/60/90-day check-ins; the form is pinned here."""

    __tablename__ = "hire"
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evaluation.id"), unique=True
    )
    started_on: Mapped[date] = mapped_column(Date)
    checkin_form_id: Mapped[str] = mapped_column(String(40))
    checkin_form_version: Mapped[str] = mapped_column(String(32))
    recorded_by: Mapped[uuid.UUID] = _fk("app_user.id", index=False)


class OutcomeCheckin(_Row, Base):
    """Append-only (trigger in migration). The hiring manager's rating of the hire at work, on the
    readiness behaviours. Outcome data only: never shown to the candidate, never sent to a model,
    never changes the released report."""

    __tablename__ = "outcome_checkin"
    __table_args__ = (
        UniqueConstraint("hire_id", "checkpoint_day"),
        CheckConstraint("checkpoint_day > 0", name="checkpoint_day_positive"),
        CheckConstraint("ownership_level BETWEEN 1 AND 5", name="ownership_level_range"),
        CheckConstraint("learning_level BETWEEN 1 AND 5", name="learning_level_range"),
        CheckConstraint(
            "still_in_role OR (ownership_level IS NULL AND learning_level IS NULL)",
            name="levels_only_in_role",
        ),
    )
    hire_id: Mapped[uuid.UUID] = _fk("hire.id")
    checkpoint_day: Mapped[int] = mapped_column(SmallInteger)
    form_sha256: Mapped[str] = mapped_column(String(64))
    still_in_role: Mapped[bool] = mapped_column(Boolean)
    ownership_level: Mapped[int | None] = mapped_column(SmallInteger)
    learning_level: Mapped[int | None] = mapped_column(SmallInteger)
    ownership_example: Mapped[str] = mapped_column(Text, default="", server_default="")
    learning_example: Mapped[str] = mapped_column(Text, default="", server_default="")
    recorded_by: Mapped[uuid.UUID] = _fk("app_user.id", index=False)


class Flag(_Row, Base):
    """Flags inform the reviewer. They never penalise the candidate automatically."""

    __tablename__ = "flag"
    evaluation_id: Mapped[uuid.UUID] = _fk("evaluation.id")
    kind: Mapped[str] = mapped_column(
        _enum(
            "flag_kind",
            "prompt_injection_detected",
            "secret_committed",
            "exceeded_time_box",
            "submission_live_contradiction",
            "incomplete_evidence",
            "snapshot_truncated",
        )
    )
    detail: Mapped[str] = mapped_column(Text, default="")


class AuditEvent(_Row, Base):
    __tablename__ = "audit_event"
    org_id: Mapped[uuid.UUID | None] = _fk("org.id", nullable=True)
    actor_id: Mapped[uuid.UUID | None] = _fk("app_user.id", nullable=True, index=False)
    actor_kind: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    data: Mapped[dict] = mapped_column(JSONB, default=dict)


APPEND_ONLY_TABLES = ("review_override", "consent_record", "audit_event", "outcome_checkin")
