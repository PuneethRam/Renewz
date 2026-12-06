"""Evaluation pipeline (architecture §6): snapshot → extract → score → propose.

Each stage commits its output and advances `evaluation.status`, so progress is visible
and a crashed run can be picked up again (`evaluations.claim` treats a run stuck for 15
minutes as stale). Rerunning is idempotent: derived rows are rebuilt from the stored
snapshot, which is pinned to one commit SHA and fetched once per submission.

Candidate code is never executed: the snapshot is a tarball unpacked as inert files by
`safe_extract`, and extraction only reads text.
"""

from __future__ import annotations

import io
import logging
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from renewz_core import audit, evaluations, llm_calls
from renewz_core import models as m
from renewz_core.blobstore import BlobStore
from renewz_core.candidates import GITHUB_REPO
from renewz_core.content import get_assignment, load_framework
from renewz_core.llm import Gateway
from renewz_core.prompts import ensure_prompt_version
from renewz_core.rules import FinalScore, weighted_index
from renewz_core.scoring import (
    DIMENSION_SCORE,
    READINESS_SCORE,
    DimensionProposal,
    EvidenceView,
    ScoreOutcome,
    score_dimension,
    score_readiness,
)
from renewz_core.settings import Settings
from renewz_worker.evidence import Redactor, extract
from renewz_worker.github import GitHubClient, RepoUnavailable
from renewz_worker.safe_extract import UnsafeArchive, safe_extract

log = logging.getLogger("renewz.pipeline")
BUDGET_EXHAUSTED = "Not scored: the evaluation's LLM token budget was used up; needs a reviewer's judgement."


@dataclass
class PipelineDeps:
    settings: Settings
    gateway: Gateway
    blobs: BlobStore
    github: GitHubClient


class Stop(Exception):
    """End the run as `failed` with a reviewer-readable reason."""


def run(session_factory: Callable[[], Session], evaluation_id: uuid.UUID, deps: PipelineDeps) -> str:
    """Run one evaluation to `proposed` (or `failed`). Returns the final status, or `skipped`."""
    with session_factory() as session:
        if not evaluations.claim(session, evaluation_id):
            return "skipped"
        ev = evaluations.get(session, evaluation_id)
        try:
            _run(session, ev, deps)
        except Stop as exc:
            session.rollback()
            _fail(session, evaluation_id, str(exc))
        except Exception as exc:  # never leave an evaluation stuck mid-stage
            log.exception("evaluation %s failed", evaluation_id)
            session.rollback()
            _fail(session, evaluation_id, f"internal error ({type(exc).__name__}); an admin can rerun it")
        return session.get(m.Evaluation, evaluation_id).status


def _fail(session: Session, evaluation_id: uuid.UUID, detail: str) -> None:
    ev = session.get(m.Evaluation, evaluation_id)
    ev.status, ev.status_detail = "failed", detail[:1000]
    audit.record(
        session,
        action="evaluation.failed",
        entity="evaluation",
        entity_id=ev.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_kind="system",
        data={"detail": ev.status_detail},
    )
    session.commit()


def _check_not_withdrawn(session: Session, inv: m.Invitation) -> None:
    session.refresh(inv)
    if inv.status == "withdrawn":
        raise Stop("candidate withdrew; processing stopped")


def _run(session: Session, ev: m.Evaluation, deps: PipelineDeps) -> None:
    sub = session.get(m.Submission, ev.submission_id)
    inv = session.get(m.Invitation, sub.invitation_id)
    candidate = session.get(m.Candidate, inv.candidate_id)
    ra = session.get(m.RoleAssignment, inv.role_assignment_id)
    cfg = session.get(m.RoleConfigVersion, ev.role_config_id)
    fw = load_framework(ev.framework_version)
    asg = get_assignment(ev.assignment_id, ev.assignment_version)
    match = GITHUB_REPO.fullmatch(sub.repo_url)
    if match is None:
        raise Stop("stored repo URL is not a GitHub repository URL")
    owner, repo = match.group(1), match.group(2)
    _check_not_withdrawn(session, inv)

    # 1. snapshot (once per submission; reruns reuse it)
    snap = session.scalar(select(m.RepoSnapshot).where(m.RepoSnapshot.submission_id == sub.id))
    if snap is None:
        snap = _snapshot(session, sub, owner, repo, deps)
    session.commit()

    # 2. deterministic extraction
    evaluations.reset_outputs(session, ev)
    redact = Redactor.for_candidate(candidate.display_name, candidate.email, owner)
    questions = {
        str(q.id): q.text
        for q in session.scalars(select(m.FollowupQuestion).where(m.FollowupQuestion.id.in_(ra.followup_ids)))
    }
    followups = [(questions[str(fid)], sub.followup_answers.get(str(fid), "")) for fid in ra.followup_ids]
    with tempfile.TemporaryDirectory(prefix="renewz-snap-") as tmp:
        try:
            result = safe_extract(
                io.BytesIO(deps.blobs.get(snap.object_key)),
                Path(tmp),
                max_bytes=deps.settings.snapshot_max_bytes,
                max_files=deps.settings.snapshot_max_files,
                partial_ok=snap.truncated,
            )
        except UnsafeArchive as exc:
            raise Stop(f"snapshot rejected by the safe extractor: {exc}") from None
        extraction = extract(
            result.root,
            result.files,
            commits=snap.commits,
            assignment_code=asg.code,
            time_box_minutes=asg.time_box_minutes,
            writeup=sub.writeup_md,
            followups=followups,
            snapshot_truncated=snap.truncated or result.truncated,
        )
    items = []
    for n, d in enumerate(extraction.items, 1):
        items.append(
            m.EvidenceItem(
                submission_id=sub.id,
                evaluation_id=ev.id,
                ref=f"E{n}",
                source=d.source,
                pointer=redact(d.pointer),
                excerpt=redact(d.excerpt),
                features=redact.apply(d.features),
            )
        )
    session.add_all(items)
    for kind, detail in extraction.flags:
        session.add(m.Flag(evaluation_id=ev.id, kind=kind, detail=redact(detail)))
    ev.status = "scoring"
    session.commit()

    # 3. LLM proposals, one call per dimension
    _check_not_withdrawn(session, inv)
    ensure_prompt_version(session, DIMENSION_SCORE, DimensionProposal.model_json_schema())
    if fw.readiness_dimensions:
        ensure_prompt_version(session, READINESS_SCORE, DimensionProposal.model_json_schema())
    views = [EvidenceView(i.ref, i.source, i.pointer, i.excerpt, i.features) for i in items]
    by_ref = {i.ref: i for i in items}
    used_tokens = 0
    outcomes: list[ScoreOutcome] = []
    for dim in fw.scored_dimensions:
        if used_tokens >= deps.settings.evaluation_max_input_tokens:
            outcome = ScoreOutcome(
                dim, "insufficient_evidence", None, "low", [], "", BUDGET_EXHAUSTED, [], failed=True
            )
        elif fw.is_readiness(dim):
            outcome = score_readiness(deps.gateway, fw, asg, dim, views)
        else:
            outcome = score_dimension(deps.gateway, fw, asg, dim, views)
        used_tokens += sum(r.input_tokens for r in outcome.records)
        rows = llm_calls.persist(session, outcome.records, evaluation_id=ev.id, blobs=deps.blobs)
        score = m.DimensionScore(
            evaluation_id=ev.id,
            dimension=dim,
            proposed_status=outcome.status,
            proposed_level=outcome.level,
            proposed_confidence=outcome.confidence,
            proposed_rationale=outcome.rationale,
            limitations=outcome.limitations,
            llm_call_id=rows[-1].id if rows else None,
            decision="pending",
        )
        session.add(score)
        session.flush()
        for c in outcome.citations:
            session.add(
                m.DimensionEvidence(
                    dimension_score_id=score.id, evidence_item_id=by_ref[c.ref].id, note=c.note, origin="llm"
                )
            )
        outcomes.append(outcome)
        session.commit()

    # 4. assemble the proposal for human review
    idx = weighted_index(
        [FinalScore(o.dimension, o.status, o.level, o.confidence) for o in outcomes],
        cfg.weights,
        fw.confidence,
    )
    for kind in idx.flags:
        session.add(
            m.Flag(
                evaluation_id=ev.id,
                kind=kind,
                detail="Two or more dimensions are low confidence or lack evidence.",
            )
        )  # noqa: E501
    session.flush()
    kinds = session.scalars(select(m.Flag.kind).where(m.Flag.evaluation_id == ev.id))
    ev.report_flags = sorted(set(kinds))
    ev.weighted_index = idx.index
    ev.status, ev.status_detail = "proposed", None
    audit.record(
        session,
        action="evaluation.proposed",
        entity="evaluation",
        entity_id=ev.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_kind="system",
        data={
            "llm_input_tokens": used_tokens,
            "failed_dimensions": [o.dimension for o in outcomes if o.failed],
        },
    )
    session.commit()


def _snapshot(
    session: Session, sub: m.Submission, owner: str, repo: str, deps: PipelineDeps
) -> m.RepoSnapshot:
    s = deps.settings
    try:
        branch, sha = deps.github.pin(owner, repo, sub.submitted_at)
        commits = deps.github.commits(
            owner, repo, sha, limit=s.snapshot_max_commits, details=s.snapshot_commit_details
        )
        tar = deps.github.tarball(
            owner, repo, sha, max_bytes=s.snapshot_max_bytes, deadline_s=s.snapshot_timeout_s
        )
    except RepoUnavailable as exc:
        raise Stop(f"could not snapshot {sub.repo_url}: {exc}") from None
    key = f"snapshots/{sub.id}/{sha}.tar.gz"
    deps.blobs.put(key, tar.data, "application/gzip")
    snap = m.RepoSnapshot(
        submission_id=sub.id,
        commit_sha=sha,
        object_key=key,
        bytes=len(tar.data),
        file_count=0,
        truncated=tar.truncated,
        default_branch=branch,
        commits=[c.as_dict() for c in commits],
    )
    sub.repo_commit_sha = sha
    session.add(snap)
    session.flush()
    # count files without keeping them: a dry extraction into a throwaway directory
    with tempfile.TemporaryDirectory(prefix="renewz-count-") as tmp:
        try:
            res = safe_extract(io.BytesIO(tar.data), Path(tmp), max_bytes=s.snapshot_max_bytes,
                               max_files=s.snapshot_max_files, partial_ok=tar.truncated)  # fmt: skip
        except UnsafeArchive as exc:
            raise Stop(f"snapshot rejected by the safe extractor: {exc}") from None
    snap.file_count, snap.truncated = len(res.files), tar.truncated or res.truncated
    return snap
