"""Human review (architecture §6 stages 5–6): decisions, overrides, live notes, approval, release.

Status flow: proposed → in_review (first reviewer action) → approved (every dimension decided;
scoring locks and identity is revealed) → released (employer admin; report becomes visible).

- **Approve** copies the LLM proposal into the final columns unchanged.
- **Override** changes level, status, confidence or cited evidence. Every changed field is an
  append-only `review_override` row with the reviewer's reason; a reason is mandatory.
- **`high` confidence** is a reviewer-only outcome and needs the framework §5 evidence mix
  (`rules.high_confidence_allowed`) among the dimension's final citations.
- **Live-verification notes** become `live_verification` evidence items that can be cited.
  A note can raise `submission_live_contradiction`. Flags never change a score by themselves.
  With a readiness framework, live notes come only from the structured live session
  (`live_session`), and a final readiness level is the locked live level moved by at most one.

Nothing here rejects, ranks or filters candidates.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from renewz_core import SCORED_DIMENSIONS, audit, evaluations, feedback, feedback_copy, live_session
from renewz_core import models as m
from renewz_core.content import load_framework
from renewz_core.errors import Conflict, Invalid, NotFound
from renewz_core.rules import EvidenceRef, FinalScore, high_confidence_allowed, weighted_index

REVIEWABLE = ("proposed", "in_review")
LIVE_SEGMENTS = ("explain", "change", "debug", "defend")


class DecisionInput(BaseModel):
    action: Literal["approve", "override"]
    status: Literal["scored", "insufficient_evidence"] | None = None
    level: int | None = Field(default=None, ge=1, le=5)
    confidence: Literal["low", "medium", "high"] | None = None
    add_evidence: list[str] = Field(default_factory=list, max_length=20)
    remove_evidence: list[str] = Field(default_factory=list, max_length=20)
    reason: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def _check(self) -> DecisionInput:
        if self.action == "approve" and (
            self.status or self.level or self.confidence or self.add_evidence or self.remove_evidence
        ):
            raise ValueError("approve takes the proposal as is; use override to change anything")
        return self


class LiveNoteInput(BaseModel):
    segment: Literal["explain", "change", "debug", "defend"]
    question: str = Field(min_length=1, max_length=2000)
    answer_summary: str = Field(min_length=1, max_length=8000)
    evidence_pointer: str | None = Field(default=None, max_length=500)
    hints: str | None = Field(default=None, max_length=2000)
    dimension_tags: list[str] = Field(default_factory=list, max_length=8)
    observed_level: int | None = Field(default=None, ge=1, le=5)
    contradicts_submission: bool = False
    contradiction_detail: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _check(self) -> LiveNoteInput:
        unknown = [d for d in self.dimension_tags if d not in SCORED_DIMENSIONS]
        if unknown:
            raise ValueError(f"unknown dimensions: {', '.join(unknown)}")
        if self.contradicts_submission and not (self.contradiction_detail or "").strip():
            raise ValueError("describe the contradiction")
        return self


# ---------------------------------------------------------------- helpers


def _str(value: object) -> str | None:
    return None if value is None else str(value)


def _invitation(session: Session, ev: m.Evaluation) -> m.Invitation:
    sub = session.get(m.Submission, ev.submission_id)
    return session.get(m.Invitation, sub.invitation_id)


def _require_reviewable(session: Session, ev: m.Evaluation) -> None:
    if ev.status not in REVIEWABLE:
        raise Conflict(f"evaluation is {ev.status}; only proposed or in-review evaluations can be reviewed")
    if _invitation(session, ev).status == "withdrawn":
        raise Conflict("the candidate withdrew; this evaluation can no longer be reviewed")


def _score(session: Session, ev: m.Evaluation, dimension: str) -> m.DimensionScore:
    if dimension not in SCORED_DIMENSIONS:
        raise NotFound("unknown dimension")
    s = session.scalar(
        select(m.DimensionScore).where(
            m.DimensionScore.evaluation_id == ev.id, m.DimensionScore.dimension == dimension
        )
    )
    if s is None:
        raise NotFound("this evaluation has no proposal for that dimension")
    return s


def _evidence_by_ref(session: Session, ev: m.Evaluation) -> dict[str, m.EvidenceItem]:
    rows = session.scalars(select(m.EvidenceItem).where(m.EvidenceItem.evaluation_id == ev.id))
    return {e.ref: e for e in rows}


def _citations(session: Session, score: m.DimensionScore) -> list[m.DimensionEvidence]:
    return list(
        session.scalars(select(m.DimensionEvidence).where(m.DimensionEvidence.dimension_score_id == score.id))
    )


def active_review(session: Session, ev: m.Evaluation) -> m.Review | None:
    return session.scalar(
        select(m.Review).where(m.Review.evaluation_id == ev.id).order_by(m.Review.started_at.desc()).limit(1)
    )


def start(session: Session, ev: m.Evaluation, *, reviewer_id: uuid.UUID) -> m.Review:
    """Open the review on first action: proposed → in_review. Reruns are blocked from here on."""
    _require_reviewable(session, ev)
    review = active_review(session, ev)
    if review is None:
        review = m.Review(evaluation_id=ev.id, reviewer_id=reviewer_id)
        session.add(review)
    if ev.status == "proposed":
        ev.status = "in_review"
        audit.record(
            session,
            action="review.started",
            entity="evaluation",
            entity_id=ev.id,
            org_id=evaluations.org_id_of(session, ev),
            actor_id=reviewer_id,
        )
    session.flush()
    return review


# ---------------------------------------------------------------- decisions


def decide(
    session: Session, ev: m.Evaluation, dimension: str, data: DecisionInput, *, reviewer_id: uuid.UUID
) -> m.DimensionScore:
    start(session, ev, reviewer_id=reviewer_id)
    score = _score(session, ev, dimension)
    fw = load_framework(ev.framework_version)
    by_ref = _evidence_by_ref(session, ev)
    cites = _citations(session, score)
    cited_ids = {c.evidence_item_id for c in cites}

    # The current value is the last reviewer decision, or the proposal if there is none yet.
    decided = score.final_status is not None
    cur_status = score.final_status if decided else score.proposed_status
    cur_level = score.final_level if decided else score.proposed_level
    cur_conf = score.final_confidence if decided else score.proposed_confidence
    if data.action == "approve":
        if score.decision == "overridden":
            # Going back to the proposal would silently undo logged overrides; log it as an override.
            raise Conflict("this dimension was overridden; record any further change as an override")
        new_status, new_level, new_conf = (
            score.proposed_status,
            score.proposed_level,
            score.proposed_confidence,
        )
        added: list[m.EvidenceItem] = []
        removed: list[m.EvidenceItem] = []
    else:
        new_status = data.status or cur_status
        new_level = None if new_status == "insufficient_evidence" else (data.level or cur_level)
        new_conf = data.confidence or ("low" if new_status == "insufficient_evidence" else cur_conf)
        unknown = [r for r in data.add_evidence + data.remove_evidence if r not in by_ref]
        if unknown:
            raise Invalid(f"unknown evidence refs: {', '.join(unknown)}")
        added = [by_ref[r] for r in dict.fromkeys(data.add_evidence) if by_ref[r].id not in cited_ids]
        removed = [by_ref[r] for r in dict.fromkeys(data.remove_evidence) if by_ref[r].id in cited_ids]

    final_ids = (cited_ids | {e.id for e in added}) - {e.id for e in removed}
    errors = []
    if new_status == "scored" and new_level is None:
        errors.append("a scored dimension needs a level")
    if new_status == "scored" and not final_ids:
        errors.append("a scored dimension needs at least one cited evidence item")
    needs_live = fw.is_readiness(dimension) and fw.readiness_policy.final_needs_live_evidence
    if new_status == "scored" and needs_live:
        if not any(e.source == "live_verification" for e in by_ref.values() if e.id in final_ids):
            errors.append(
                f"a scored {fw.readiness(dimension).name} level needs at least one cited live-session note; "
                "the automatic proposal is from written work only"
            )
    final_items = [e for e in by_ref.values() if e.id in final_ids]
    errors += live_session.combination_errors(
        session, ev, dimension, status=new_status, level=new_level, cited=final_items
    )
    if new_conf == "high":
        if not high_confidence_allowed([EvidenceRef(e.source) for e in final_items], fw.confidence):
            req = fw.confidence.high_requires
            errors.append(
                f"high confidence needs {req.min_items}+ cited items from {req.min_source_types}+ "
                f"source types, including {' or '.join(req.one_of_sources)}"
            )
    if errors:
        raise Invalid(errors)

    changes: list[tuple[str, str | None, str | None]] = []
    if data.action == "override":
        for field, before, after in (
            ("status", cur_status, new_status),
            ("level", cur_level, new_level),
            ("confidence", cur_conf, new_conf),
        ):
            if before != after:
                changes.append((field, _str(before), _str(after)))
        changes += [("evidence_added", None, e.ref) for e in added]
        changes += [("evidence_removed", e.ref, None) for e in removed]
        if not changes:
            raise Invalid("this override changes nothing; approve the proposal instead")
        if not data.reason.strip():
            raise Invalid("an override needs a reason")

    for field, before, after in changes:
        session.add(
            m.ReviewOverride(
                dimension_score_id=score.id,
                reviewer_id=reviewer_id,
                field=field,
                from_value=before,
                to_value=after,
                reason=data.reason.strip(),
            )
        )
    for e in added:
        session.add(
            m.DimensionEvidence(dimension_score_id=score.id, evidence_item_id=e.id, origin="reviewer")
        )
    removed_ids = {e.id for e in removed}
    for c in cites:
        if c.evidence_item_id in removed_ids:
            session.delete(c)

    score.final_status, score.final_level, score.final_confidence = new_status, new_level, new_conf
    score.decision = "approved" if data.action == "approve" else "overridden"
    session.flush()
    audit.record(
        session,
        action="review.dimension_approved" if data.action == "approve" else "review.dimension_overridden",
        entity="dimension_score",
        entity_id=score.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_id=reviewer_id,
        data={"evaluation_id": str(ev.id), "dimension": dimension, "changes": [c[0] for c in changes]},
    )
    return score


# ---------------------------------------------------------------- live verification


def add_live_note(
    session: Session, ev: m.Evaluation, data: LiveNoteInput, *, reviewer_id: uuid.UUID
) -> tuple[m.LiveVerificationNote, m.EvidenceItem]:
    """Store a structured note and expose it as a citable `live_verification` evidence item."""
    if load_framework(ev.framework_version).readiness_dimensions:
        raise Conflict("this assessment has a structured live session; record its notes there")
    start(session, ev, reviewer_id=reviewer_id)
    note = m.LiveVerificationNote(
        evaluation_id=ev.id,
        segment=data.segment,
        question=data.question.strip(),
        answer_summary=data.answer_summary.strip(),
        evidence_pointer=data.evidence_pointer,
        hints=data.hints,
        dimension_tags=list(dict.fromkeys(data.dimension_tags)),
        observed_level=data.observed_level,
    )
    session.add(note)
    session.flush()
    refs = session.scalars(select(m.EvidenceItem.ref).where(m.EvidenceItem.evaluation_id == ev.id))
    next_n = max((int(r[1:]) for r in refs), default=0) + 1
    excerpt = f"Q: {note.question}\nA (interviewer summary): {note.answer_summary}"
    if note.hints:
        excerpt += f"\nHints given: {note.hints}"
    item = m.EvidenceItem(
        submission_id=ev.submission_id,
        evaluation_id=ev.id,
        ref=f"E{next_n}",
        source="live_verification",
        pointer=f"live:{note.segment}:{note.id}",
        excerpt=excerpt,
        features={
            "segment": note.segment,
            "dimension_tags": note.dimension_tags,
            "observed_level": note.observed_level,
            "evidence_pointer": note.evidence_pointer,
            "hints_given": bool(note.hints),
        },
    )
    session.add(item)
    if data.contradicts_submission:
        session.add(
            m.Flag(
                evaluation_id=ev.id,
                kind="submission_live_contradiction",
                detail=f"{item.ref}: {data.contradiction_detail.strip()}",
            )
        )
        ev.report_flags = sorted(set(ev.report_flags or []) | {"submission_live_contradiction"})
    session.flush()
    audit.record(
        session,
        action="review.live_note_added",
        entity="live_verification_note",
        entity_id=note.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_id=reviewer_id,
        data={
            "evaluation_id": str(ev.id),
            "evidence_ref": item.ref,
            "contradiction": data.contradicts_submission,
        },
    )
    return note, item


# ---------------------------------------------------------------- approve and release


def approve(
    session: Session, ev: m.Evaluation, *, reviewer_id: uuid.UUID, now: datetime | None = None
) -> None:
    """Lock scoring once every dimension has a decision; compute the final index and reveal identity."""
    _require_reviewable(session, ev)
    now = now or datetime.now(UTC)
    scores = list(session.scalars(select(m.DimensionScore).where(m.DimensionScore.evaluation_id == ev.id)))
    fw = load_framework(ev.framework_version)
    decided = {s.dimension for s in scores if s.decision != "pending"}
    pending = [d for d in fw.scored_dimensions if d not in decided]
    if pending:
        raise Conflict(f"decide every dimension first; still pending: {', '.join(pending)}")
    waiting = feedback.approval_blocker(session, ev, now=now)
    if waiting:
        raise Conflict(f"wait for the feedback round: {waiting}")
    waiting = live_session.approval_blocker(session, ev)
    if waiting:
        raise Conflict(f"finish the live session first: {waiting}")
    cfg = session.get(m.RoleConfigVersion, ev.role_config_id)
    idx = weighted_index(
        [FinalScore(s.dimension, s.final_status, s.final_level, s.final_confidence) for s in scores],
        cfg.weights,
        fw.confidence,
    )
    # incomplete_evidence is recomputed from the final scores; reviewer-raised flags stay.
    for f in session.scalars(
        select(m.Flag).where(m.Flag.evaluation_id == ev.id, m.Flag.kind == "incomplete_evidence")
    ):
        session.delete(f)
    for kind in idx.flags:
        session.add(
            m.Flag(
                evaluation_id=ev.id,
                kind=kind,
                detail="Two or more dimensions are low confidence or lack evidence after review.",
            )
        )
    session.flush()
    ev.report_flags = sorted(set(session.scalars(select(m.Flag.kind).where(m.Flag.evaluation_id == ev.id))))
    ev.weighted_index = idx.index
    review = start(session, ev, reviewer_id=reviewer_id)
    ev.status, ev.status_detail = "approved", None
    review.approved_at = now
    review.identity_revealed_at = now
    session.flush()
    audit.record(
        session,
        action="review.approved",
        entity="evaluation",
        entity_id=ev.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_id=reviewer_id,
        data={
            "weighted_index": str(idx.index) if idx.index is not None else None,
            "renormalised": idx.renormalised,
            "overridden": [s.dimension for s in scores if s.decision == "overridden"],
        },
    )


def release(session: Session, ev: m.Evaluation, *, actor_id: uuid.UUID, now: datetime | None = None) -> None:
    if ev.status != "approved":
        raise Conflict(f"evaluation is {ev.status}; only approved evaluations can be released")
    if _invitation(session, ev).status == "withdrawn":
        raise Conflict("the candidate withdrew; the report cannot be released")
    blocker = feedback_copy.release_blocker(session, ev)
    if blocker:
        raise Conflict(blocker)
    ev.status, ev.released_at = "released", now or datetime.now(UTC)
    session.flush()
    audit.record(
        session,
        action="report.released",
        entity="evaluation",
        entity_id=ev.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_id=actor_id,
    )


# ---------------------------------------------------------------- views


def queue(session: Session, org_id: uuid.UUID) -> list[dict]:
    """Evaluations waiting for or under review, oldest submission first. No identity, no scores."""
    rows = session.execute(
        select(m.Evaluation, m.Submission, m.JobRole)
        .join(m.Submission, m.Submission.id == m.Evaluation.submission_id)
        .join(m.Invitation, m.Invitation.id == m.Submission.invitation_id)
        .join(m.Candidate, m.Candidate.id == m.Invitation.candidate_id)
        .join(m.RoleConfigVersion, m.RoleConfigVersion.id == m.Evaluation.role_config_id)
        .join(m.JobRole, m.JobRole.id == m.RoleConfigVersion.job_role_id)
        .where(
            m.Candidate.org_id == org_id,
            m.Evaluation.status.in_(REVIEWABLE),
            m.Invitation.status != "withdrawn",
        )
        .order_by(m.Submission.submitted_at, m.Evaluation.id)
    )
    out = []
    for ev, sub, role in rows:
        decided = session.scalar(
            select(func.count()).where(
                m.DimensionScore.evaluation_id == ev.id, m.DimensionScore.decision != "pending"
            )
        )
        out.append(
            {
                "evaluation_id": ev.id,
                "status": ev.status,
                "role_id": role.id,
                "role_title": role.title,
                "assignment": f"{ev.assignment_id}@{ev.assignment_version}",
                "submitted_at": sub.submitted_at,
                "flags": ev.report_flags,
                "decided_dimensions": decided,
            }
        )
    return out


def identity(session: Session, ev: m.Evaluation) -> dict | None:
    """Candidate identity, only once scoring is locked (approved or released)."""
    if ev.status not in ("approved", "released"):
        return None
    inv = _invitation(session, ev)
    cand = session.get(m.Candidate, inv.candidate_id)
    sub = session.get(m.Submission, ev.submission_id)
    return {"name": cand.display_name, "email": cand.email, "repo_url": sub.repo_url}


def overrides_view(session: Session, ev: m.Evaluation) -> list[dict]:
    rows = session.execute(
        select(m.ReviewOverride, m.DimensionScore.dimension)
        .join(m.DimensionScore, m.DimensionScore.id == m.ReviewOverride.dimension_score_id)
        .where(m.DimensionScore.evaluation_id == ev.id)
        .order_by(m.ReviewOverride.created_at, m.ReviewOverride.id)
    )
    return [
        {
            "dimension": dim,
            "field": o.field,
            "from": o.from_value,
            "to": o.to_value,
            "reason": o.reason,
            "reviewer_id": o.reviewer_id,
            "at": o.created_at,
        }
        for o, dim in rows
    ]


def live_notes_view(session: Session, ev: m.Evaluation) -> list[dict]:
    notes = session.scalars(
        select(m.LiveVerificationNote)
        .where(m.LiveVerificationNote.evaluation_id == ev.id)
        .order_by(m.LiveVerificationNote.created_at, m.LiveVerificationNote.id)
    )
    refs = {
        e.pointer.rsplit(":", 1)[1]: e.ref
        for e in session.scalars(
            select(m.EvidenceItem).where(
                m.EvidenceItem.evaluation_id == ev.id, m.EvidenceItem.source == "live_verification"
            )
        )
    }
    return [
        {
            "id": n.id,
            "evidence_ref": refs.get(str(n.id)),
            "segment": n.segment,
            "question": n.question,
            "answer_summary": n.answer_summary,
            "evidence_pointer": n.evidence_pointer,
            "hints": n.hints,
            "dimension_tags": n.dimension_tags,
            "observed_level": n.observed_level,
            "created_at": n.created_at,
        }
        for n in notes
    ]


def workbench_view(session: Session, ev: m.Evaluation) -> dict:
    """Everything the reviewer needs on one page. Identity appears only after approval."""
    asg = session.get(m.AssignmentVersion, role_assignment(session, ev).assignment_version_id)
    review = active_review(session, ev)
    return {
        **evaluations.view(session, ev),
        "evidence_items": evaluations.evidence_view(session, ev),
        "live_notes": live_notes_view(session, ev),
        "feedback": feedback.reviewer_view(session, ev),
        "live_session": live_session.reviewer_view(session, ev),
        "candidate_feedback": feedback_copy.reviewer_view(session, ev),
        "overrides": overrides_view(session, ev),
        "verification_guide": asg.verification,
        "review": None
        if review is None
        else {
            "reviewer_id": review.reviewer_id,
            "started_at": review.started_at,
            "approved_at": review.approved_at,
        },
        "identity": identity(session, ev),
    }


def role_assignment(session: Session, ev: m.Evaluation) -> m.RoleAssignment:
    return session.get(m.RoleAssignment, _invitation(session, ev).role_assignment_id)
