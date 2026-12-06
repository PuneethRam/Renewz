"""Evaluation records: created on submission, advanced by the worker, read by employers and reviewers.

Status flow: queued → extracting → scoring → proposed, then human review in `review`
(→ in_review → approved → released). `failed` carries a `status_detail`. Every version the framework §7 data
contract needs is copied onto the row when it is created, so later content or prompt
releases never change what an existing evaluation was assessed against.

Views never include candidate identity (name, email, repo owner): reviewers score
anonymised work. Nothing here ranks, filters or sorts candidates by score.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from renewz_core import PIPELINE_VERSION, READINESS_DIMENSIONS, SCORED_DIMENSIONS, audit
from renewz_core import models as m
from renewz_core.errors import Conflict, NotFound

RUNNING = ("extracting", "scoring")
RERUNNABLE = ("failed", "proposed")
STALE_AFTER = timedelta(minutes=15)


def job_id(evaluation_id: uuid.UUID) -> str:
    """arq job id: one queued job per evaluation at a time."""
    return f"evaluate:{evaluation_id}"


def create_for_submission(session: Session, sub: m.Submission) -> m.Evaluation:
    inv = session.get(m.Invitation, sub.invitation_id)
    ra = session.get(m.RoleAssignment, inv.role_assignment_id)
    cfg = session.get(m.RoleConfigVersion, ra.role_config_version_id)
    av = session.get(m.AssignmentVersion, ra.assignment_version_id)
    rubric = session.get(m.RubricVersion, ra.rubric_version_id)
    fw = session.get(m.FrameworkVersion, cfg.framework_version_id)
    ev = m.Evaluation(
        submission_id=sub.id,
        framework_version=fw.version,
        role_config_id=cfg.id,
        role_config_version=cfg.version,
        assignment_id=av.assignment.code,
        assignment_version=av.version,
        rubric_version=rubric.version,
        pipeline_version=PIPELINE_VERSION,
        status="queued",
        report_flags=[],
    )
    session.add(ev)
    session.flush()
    return ev


def get(session: Session, evaluation_id: uuid.UUID) -> m.Evaluation:
    ev = session.get(m.Evaluation, evaluation_id)
    if ev is None:
        raise NotFound("evaluation not found")
    return ev


def org_id_of(session: Session, ev: m.Evaluation) -> uuid.UUID:
    sub = session.get(m.Submission, ev.submission_id)
    inv = session.get(m.Invitation, sub.invitation_id)
    return session.get(m.Candidate, inv.candidate_id).org_id


def claim(session: Session, evaluation_id: uuid.UUID, *, now: datetime | None = None) -> bool:
    """Atomically move queued (or stale running) → extracting. False if another worker has it."""
    now = now or datetime.now(UTC)
    res = session.execute(
        update(m.Evaluation)
        .where(
            m.Evaluation.id == evaluation_id,
            (m.Evaluation.status == "queued")
            | (m.Evaluation.status.in_(RUNNING) & (m.Evaluation.updated_at < now - STALE_AFTER)),
        )
        .values(status="extracting", status_detail=None, updated_at=now)
    )
    session.commit()
    return res.rowcount == 1


def pending_ids(session: Session, *, now: datetime | None = None) -> list[uuid.UUID]:
    """Queued evaluations plus running ones whose worker died (for the worker's sweep)."""
    now = now or datetime.now(UTC)
    return list(
        session.scalars(
            select(m.Evaluation.id).where(
                (m.Evaluation.status == "queued")
                | (m.Evaluation.status.in_(RUNNING) & (m.Evaluation.updated_at < now - STALE_AFTER))
            )
        )
    )


def request_rerun(session: Session, ev: m.Evaluation, *, actor_id: uuid.UUID) -> None:
    """Discard pipeline output and queue again. Not allowed once human review has started."""
    if ev.status not in RERUNNABLE:
        raise Conflict(f"evaluation is {ev.status}; only failed or proposed evaluations can be rerun")
    reset_outputs(session, ev)
    ev.status, ev.status_detail = "queued", None
    session.flush()
    audit.record(
        session,
        action="evaluation.rerun_requested",
        entity="evaluation",
        entity_id=ev.id,
        org_id=org_id_of(session, ev),
        actor_id=actor_id,
    )


def reset_outputs(session: Session, ev: m.Evaluation) -> None:
    """Delete derived rows (scores, citations, flags, evidence). `llm_call` rows are kept as history."""
    score_ids = select(m.DimensionScore.id).where(m.DimensionScore.evaluation_id == ev.id)
    for model, cond in (
        (m.DimensionEvidence, m.DimensionEvidence.dimension_score_id.in_(score_ids)),
        (m.DimensionScore, m.DimensionScore.evaluation_id == ev.id),
        (m.Flag, m.Flag.evaluation_id == ev.id),
        (m.EvidenceItem, m.EvidenceItem.evaluation_id == ev.id),
    ):
        for row in session.scalars(select(model).where(cond)):
            session.delete(row)
    ev.report_flags, ev.weighted_index = [], None
    session.flush()


# ---------------------------------------------------------------- read views


def summary(ev: m.Evaluation | None) -> dict | None:
    if ev is None:
        return None
    return {"id": ev.id, "status": ev.status, "status_detail": ev.status_detail}


def for_submission(session: Session, submission_id: uuid.UUID) -> m.Evaluation | None:
    return session.scalar(
        select(m.Evaluation)
        .where(m.Evaluation.submission_id == submission_id)
        .order_by(m.Evaluation.created_at.desc())
        .limit(1)
    )


def _evidence_rows(session: Session, ev: m.Evaluation) -> list[m.EvidenceItem]:
    rows = session.scalars(select(m.EvidenceItem).where(m.EvidenceItem.evaluation_id == ev.id))
    return sorted(rows, key=lambda e: int(e.ref[1:]))


def evidence_view(session: Session, ev: m.Evaluation) -> list[dict]:
    return [
        {
            "id": e.id,
            "ref": e.ref,
            "source": e.source,
            "pointer": e.pointer,
            "excerpt": e.excerpt,
            "features": e.features,
        }
        for e in _evidence_rows(session, ev)
    ]


def view(session: Session, ev: m.Evaluation) -> dict:
    """Anonymised evaluation: versions, status, flags, proposals with citations, LLM audit trail."""
    refs = {e.id: e.ref for e in _evidence_rows(session, ev)}
    scores = session.scalars(select(m.DimensionScore).where(m.DimensionScore.evaluation_id == ev.id))
    by_dim = {s.dimension: s for s in scores}
    dimensions = []
    for dim in SCORED_DIMENSIONS:
        s = by_dim.get(dim)
        if s is None:
            continue
        cites = session.scalars(
            select(m.DimensionEvidence).where(m.DimensionEvidence.dimension_score_id == s.id)
        )
        dimensions.append(
            {
                "dimension": dim,
                "group": "readiness" if dim in READINESS_DIMENSIONS else "technical",
                "proposed_status": s.proposed_status,
                "proposed_level": s.proposed_level,
                "proposed_confidence": s.proposed_confidence,
                "proposed_rationale": s.proposed_rationale,
                "limitations": s.limitations,
                "evidence": [
                    {
                        "ref": refs.get(c.evidence_item_id),
                        "evidence_item_id": c.evidence_item_id,
                        "note": c.note,
                        "origin": c.origin,
                    }
                    for c in sorted(cites, key=lambda c: int((refs.get(c.evidence_item_id) or "E0")[1:]))
                ],
                "llm_call_id": s.llm_call_id,
                "decision": s.decision,
                "final_level": s.final_level,
                "final_status": s.final_status,
                "final_confidence": s.final_confidence,
            }
        )
    flags = session.scalars(select(m.Flag).where(m.Flag.evaluation_id == ev.id).order_by(m.Flag.created_at))
    calls = session.scalars(
        select(m.LlmCall).where(m.LlmCall.evaluation_id == ev.id).order_by(m.LlmCall.created_at, m.LlmCall.id)
    )
    return {
        "id": ev.id,
        "submission_id": ev.submission_id,
        "status": ev.status,
        "status_detail": ev.status_detail,
        "versions": {
            "framework": ev.framework_version,
            "role_config_id": ev.role_config_id,
            "role_config": ev.role_config_version,
            "assignment": f"{ev.assignment_id}@{ev.assignment_version}",
            "rubric": ev.rubric_version,
            "pipeline": ev.pipeline_version,
        },
        "flags": [{"kind": f.kind, "detail": f.detail} for f in flags],
        "provisional_index": ev.weighted_index,
        "index_note": (
            "Provisional, from LLM proposals before human review. Always read it with the dimension profile."
        ),
        "dimensions": dimensions,
        "llm_calls": [
            {
                "id": c.id,
                "purpose": c.purpose,
                "provider": c.model_provider,
                "model": c.model_id,
                "prompt": f"{c.prompt_name}@{c.prompt_version}",
                "prompt_sha256": c.prompt_sha256,
                "status": c.status,
                "error": c.error,
                "input_tokens": c.input_tokens,
                "output_tokens": c.output_tokens,
                "latency_ms": c.latency_ms,
                "cost_usd_micros": c.cost_usd_micros,
            }
            for c in calls
        ],
        "created_at": ev.created_at,
        "updated_at": ev.updated_at,
    }
