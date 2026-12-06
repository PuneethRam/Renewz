"""Capability reports and side-by-side comparison (architecture §8 Reports, §9).

A report is built from the reviewer's final decisions, never from raw LLM proposals. The
weighted index is always returned together with the dimension profile, and the comparison
keeps the order the employer chose: nothing here ranks, sorts or filters by score.

Strengths and development areas are plain readings of the framework scale (level 4+ and
level 2 or below). They describe evidence in this one assignment; they are not verdicts.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from renewz_core import DIMENSIONS, SCORED_DIMENSIONS, feedback_copy, review
from renewz_core import models as m
from renewz_core.content import load_framework
from renewz_core.errors import Conflict, Invalid, NotFound

REPORTABLE = ("approved", "released")
STRENGTH_MIN, DEVELOPMENT_MAX = 4, 2
INDEX_NOTE = (
    "Weighted by this role's employer weights over reviewed dimensions. Read it with the profile: "
    "the same index can hide very different strengths."
)
TESTS_NOT_RUN = "Tests were read, not run. Nothing in the submission was executed."
READINESS_NOTE = (
    "Startup readiness: observed work behaviours in this assessment, each scored from cited evidence that "
    "includes the live session, and approved by a reviewer. Not weighted and not part of the index. "
    "Never based on personality, age, hours worked or reply speed."
)


def require_reportable(ev: m.Evaluation) -> None:
    if ev.status not in REPORTABLE:
        raise Conflict(f"evaluation is {ev.status}; a report exists only after review approval")


def _job_role(session: Session, ev: m.Evaluation) -> m.JobRole:
    cfg = session.get(m.RoleConfigVersion, ev.role_config_id)
    return session.get(m.JobRole, cfg.job_role_id)


def build(session: Session, ev: m.Evaluation, *, for_candidate: bool = False) -> dict:
    require_reportable(ev)
    fw = load_framework(ev.framework_version)
    cfg = session.get(m.RoleConfigVersion, ev.role_config_id)
    role = _job_role(session, ev)
    asg = session.get(m.AssignmentVersion, review.role_assignment(session, ev).assignment_version_id)
    items = {
        e.id: e for e in session.scalars(select(m.EvidenceItem).where(m.EvidenceItem.evaluation_id == ev.id))
    }
    scores = {
        s.dimension: s
        for s in session.scalars(select(m.DimensionScore).where(m.DimensionScore.evaluation_id == ev.id))
    }
    overrides = review.overrides_view(session, ev)

    def entry(dim: str, name: str) -> dict:
        s = scores[dim]
        cites = session.scalars(
            select(m.DimensionEvidence).where(m.DimensionEvidence.dimension_score_id == s.id)
        )
        evidence = sorted(
            (
                {
                    "ref": items[c.evidence_item_id].ref,
                    "source": items[c.evidence_item_id].source,
                    "pointer": items[c.evidence_item_id].pointer,
                    "excerpt": items[c.evidence_item_id].excerpt,
                    "note": c.note,
                    "added_by": "reviewer" if c.origin == "reviewer" else "automatic proposal",
                }
                for c in cites
            ),
            key=lambda e: int(e["ref"][1:]),
        )
        return {
            "dimension": dim,
            "name": name,
            "status": s.final_status,
            "level": s.final_level,
            "level_label": fw.scale[s.final_level]["label"] if s.final_level else None,
            "confidence": s.final_confidence,
            "decision": s.decision,
            "rationale": s.proposed_rationale,
            "limitations": s.limitations,
            # one override can change several fields, each logged with the same reason
            "review_reasons": list(dict.fromkeys(o["reason"] for o in overrides if o["dimension"] == dim)),
            "evidence": evidence,
        }

    # Startup readiness first (framework 2.0.0+): never weighted, never part of the index.
    readiness = [entry(d.key, d.name) for d in fw.readiness_dimensions]
    profile = [entry(dim, fw.dimension(dim).name) | {"weight": cfg.weights[dim]} for dim in DIMENSIONS]

    scored = [p for p in profile if p["status"] == "scored"]
    flags = session.scalars(select(m.Flag).where(m.Flag.evaluation_id == ev.id).order_by(m.Flag.created_at))
    verify_live = [
        {
            "dimension": p["dimension"],
            "name": p["name"],
            "why": "insufficient evidence"
            if p["status"] == "insufficient_evidence"
            else f"{p['confidence']} confidence",
        }
        for p in readiness + profile
        if p["status"] == "insufficient_evidence" or p["confidence"] != "high"
    ]
    scored_readiness = [p for p in readiness if p["status"] == "scored"]
    calls = session.scalars(
        select(m.LlmCall).where(m.LlmCall.evaluation_id == ev.id, m.LlmCall.status == "ok")
    )
    models = sorted({f"{c.model_provider}:{c.model_id} ({c.prompt_name}@{c.prompt_version})" for c in calls})
    rev = review.active_review(session, ev)

    report = {
        "evaluation_id": ev.id,
        "status": ev.status,
        "released_at": ev.released_at,
        "approved_at": rev.approved_at if rev else None,
        "role": {"id": role.id, "title": role.title, "role_key": role.role_key},
        "assignment": {
            "code": ev.assignment_id,
            "version": ev.assignment_version,
            "title": asg.assignment.title,
        },
        "versions": {
            "framework": ev.framework_version,
            "role_config": ev.role_config_version,
            "assignment": f"{ev.assignment_id}@{ev.assignment_version}",
            "rubric": ev.rubric_version,
            "pipeline": ev.pipeline_version,
            "models": models,
        },
        "index": ev.weighted_index,
        "index_note": INDEX_NOTE,
        "index_renormalised": len(scored) < len(DIMENSIONS),
        "incomplete_evidence": "incomplete_evidence" in (ev.report_flags or []),
        "readiness": readiness,
        "readiness_note": READINESS_NOTE if readiness else None,
        "profile": profile,
        "strengths": [p["name"] for p in scored_readiness + scored if p["level"] >= STRENGTH_MIN],
        "development_areas": [p["name"] for p in scored_readiness + scored if p["level"] <= DEVELOPMENT_MAX],
        "verify_live": verify_live,
        "verification_guide": asg.verification,
        "flags": [{"kind": f.kind, "detail": f.detail} for f in flags],
        "limitations": [TESTS_NOT_RUN],
        "live_notes": review.live_notes_view(session, ev),
    }
    if for_candidate:
        # The candidate sees their own report; reviewer IDs, interviewer notes and flags stay internal.
        report.pop("flags")
        report.pop("verification_guide")
        report.pop("live_notes")
        report["feedback_copy"] = feedback_copy.candidate_copy(session, ev, report["readiness"])
        # A cited live note is an interviewer note too: say it was cited, not what it says.
        for p in report["readiness"] + report["profile"]:
            for e in p["evidence"]:
                if e["source"] == "live_verification":
                    e.update(pointer=None, excerpt=None, note=None)
    else:
        report["candidate"] = review.identity(session, ev)
        report["overrides"] = overrides
    return report


def compare(session: Session, role: m.JobRole, evaluation_ids: list[uuid.UUID]) -> dict:
    """Dimension profiles side by side, in the order requested. Released reports only."""
    if not 2 <= len(evaluation_ids) <= 6:
        raise Invalid("compare 2 to 6 candidates")
    if len(set(evaluation_ids)) != len(evaluation_ids):
        raise Invalid("each candidate can appear once")
    columns = []
    for eid in evaluation_ids:
        ev = session.get(m.Evaluation, eid)
        if ev is None or _job_role(session, ev).id != role.id:
            raise NotFound(f"evaluation {eid} is not part of this role")
        if ev.status != "released":
            raise Conflict(f"evaluation {eid} has not been released")
        scores = {
            s.dimension: s
            for s in session.scalars(select(m.DimensionScore).where(m.DimensionScore.evaluation_id == ev.id))
        }
        cfg = session.get(m.RoleConfigVersion, ev.role_config_id)
        columns.append(
            {
                "evaluation_id": ev.id,
                "candidate": review.identity(session, ev),
                "role_config": ev.role_config_version,
                "weights": cfg.weights,
                "index": ev.weighted_index,
                "incomplete_evidence": "incomplete_evidence" in (ev.report_flags or []),
                "flags": ev.report_flags,
                "dimensions": {
                    d: {
                        "status": scores[d].final_status,
                        "level": scores[d].final_level,
                        "confidence": scores[d].final_confidence,
                    }
                    for d in SCORED_DIMENSIONS
                    if d in scores
                },
            }
        )
    return {
        "role_id": role.id,
        "dimensions": [d for d in SCORED_DIMENSIONS if any(d in c["dimensions"] for c in columns)],
        "order": "as requested; never sorted by score",
        "index_note": INDEX_NOTE,
        "columns": columns,
    }


def released_for_role(session: Session, role: m.JobRole) -> list[dict]:
    """Released evaluations for a role, in submission order (for picking who to compare)."""
    rows = session.execute(
        select(m.Evaluation, m.Submission)
        .join(m.Submission, m.Submission.id == m.Evaluation.submission_id)
        .join(m.RoleConfigVersion, m.RoleConfigVersion.id == m.Evaluation.role_config_id)
        .where(m.RoleConfigVersion.job_role_id == role.id, m.Evaluation.status == "released")
        .order_by(m.Submission.submitted_at, m.Evaluation.id)
    )
    return [{"evaluation_id": ev.id, "candidate": review.identity(session, ev)} for ev, _ in rows]
