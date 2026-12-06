"""Process a candidate's feedback reply: pin Part 2 → static diff → evidence → re-propose Learning.

The Part 2 commit is the newest commit on the default branch at or before the reply, read as a
tarball and unpacked as inert files by `safe_extract`, exactly like Part 1. The diff against the
pinned Part 1 snapshot is computed in Python from the two file trees; nothing is cloned, built
or run. A rewritten history (Part 1 commit no longer an ancestor) is noted for the reviewer and
never held against the candidate.

Evidence added (the Learning dimension's written sources): one `feedback_replies` item per
comment, one `learning_note` item, and `revision_diff` items (a summary plus the most changed
files). Commit times and the reply time are never stored on evidence or shown to scoring.
Reprocessing replaces these items, so a rerun is idempotent.
"""

from __future__ import annotations

import difflib
import io
import logging
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from renewz_core import audit, evaluations, llm_calls
from renewz_core import feedback as fb
from renewz_core import models as m
from renewz_core.candidates import GITHUB_REPO
from renewz_core.content import get_assignment, load_framework
from renewz_core.prompts import ensure_prompt_version
from renewz_core.scoring import READINESS_SCORE, DimensionProposal, EvidenceView, score_readiness
from renewz_worker.evidence import EvidenceDraft, Redactor, _clip, _read_text, _scan_injection
from renewz_worker.github import RepoUnavailable
from renewz_worker.pipeline import PipelineDeps
from renewz_worker.safe_extract import UnsafeArchive, safe_extract

log = logging.getLogger("renewz.feedback")
FEEDBACK_SOURCES = ("feedback_replies", "revision_diff", "learning_note")
MAX_DIFF_FILES = 10
DIFF_EXCERPT_CHARS = 2500
CONTEXT_LINES = 2


class Stop(Exception):
    """End processing as `failed` with a reviewer-readable reason."""


@dataclass
class Tree:
    root: Path
    files: list[str]


def diff_trees(before: Tree, after: Tree) -> list[EvidenceDraft]:
    """`revision_diff` evidence: a summary, then unified diffs of the most changed text files."""
    old, new = set(before.files), set(after.files)
    changed: list[tuple[int, str, str]] = []
    binary_changed: list[str] = []
    for path in sorted(old | new):
        a = _read_text(before.root / path) if path in old else ""
        b = _read_text(after.root / path) if path in new else ""
        if a is None or b is None:
            if (
                path not in (old & new)
                or (before.root / path).read_bytes() != (after.root / path).read_bytes()
            ):
                binary_changed.append(path)
            continue
        if a == b:
            continue
        lines = list(
            difflib.unified_diff(
                a.splitlines(), b.splitlines(),
                fromfile=f"part1/{path}" if path in old else "/dev/null",
                tofile=f"part2/{path}" if path in new else "/dev/null",
                n=CONTEXT_LINES, lineterm="",
            )
        )  # fmt: skip
        size = sum(1 for ln in lines if ln[:1] in "+-" and not ln.startswith(("+++", "---")))
        changed.append((size, path, "\n".join(lines)))
    added = sorted(new - old)
    removed = sorted(old - new)
    modified = sorted(p for _, p, _ in changed if p in old and p in new)
    summary = EvidenceDraft(
        source="revision_diff",
        pointer="diff:part1..part2",
        excerpt=_clip(
            "\n".join(
                [f"Files changed between Part 1 and Part 2: {len(changed) + len(binary_changed)}."]
                + [f"modified: {p}" for p in modified]
                + [f"added: {p}" for p in added]
                + [f"removed: {p}" for p in removed]
                + [f"binary or oversized, not shown: {p}" for p in binary_changed]
            )
        ),
        features={
            "files_modified": len(modified),
            "files_added": len(added),
            "files_removed": len(removed),
            "lines_changed": sum(s for s, _, _ in changed),
            "read_statically": True,
            "note": "Diff of two pinned snapshots, read as text. Nothing was run.",
        },
    )
    items = [summary]
    for size, path, text in sorted(changed, key=lambda c: (-c[0], c[1]))[:MAX_DIFF_FILES]:
        items.append(
            EvidenceDraft(
                source="revision_diff",
                pointer=f"diff:{path}",
                excerpt=_clip(text, DIFF_EXCERPT_CHARS),
                features={
                    "lines_changed": size,
                    "status": "added" if path in added else ("removed" if path in removed else "modified"),
                },
            )  # fmt: skip
        )
    return items


def reply_items(comments: list[m.FeedbackComment], note: dict) -> list[EvidenceDraft]:
    items = []
    for i, c in enumerate(comments, 1):
        items.append(
            EvidenceDraft(
                source="feedback_replies",
                pointer=f"feedback:R{i}:{c.kind}",
                excerpt=_clip(
                    f"Comment R{i} ({fb.KIND_LABELS[c.kind]}):\n{c.body_md}\n\n"
                    f"Candidate's reply:\n{c.reply_md}"
                ),
                features={"comment": f"R{i}", "kind": c.kind},
            )
        )
    items.append(
        EvidenceDraft(
            source="learning_note",
            pointer="feedback:learning-note",
            excerpt=_clip(
                f"What I changed: {note['changed']}\nWhat I learned: {note['learned']}\n"
                f"What I'd do differently next time: {note['differently']}"
            ),
        )
    )
    return items


# ---------------------------------------------------------------- run


def claim(session: Session, round_id: uuid.UUID, *, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    res = session.execute(
        update(m.FeedbackRound)
        .where(
            m.FeedbackRound.id == round_id,
            (m.FeedbackRound.status == "replied")
            | (
                (m.FeedbackRound.status == "processing")
                & (m.FeedbackRound.updated_at < now - evaluations.STALE_AFTER)
            ),
        )
        .values(status="processing", status_detail=None, updated_at=now)
    )
    session.commit()
    return res.rowcount == 1


def run(session_factory: Callable[[], Session], round_id: uuid.UUID, deps: PipelineDeps) -> str:
    with session_factory() as session:
        if not claim(session, round_id):
            return "skipped"
        try:
            _run(session, session.get(m.FeedbackRound, round_id), deps)
        except Stop as exc:
            session.rollback()
            _fail(session, round_id, str(exc))
        except Exception as exc:
            log.exception("feedback round %s failed", round_id)
            session.rollback()
            _fail(session, round_id, f"internal error ({type(exc).__name__}); a reviewer can retry it")
        return session.get(m.FeedbackRound, round_id).status


def _fail(session: Session, round_id: uuid.UUID, detail: str) -> None:
    rnd = session.get(m.FeedbackRound, round_id)
    rnd.status, rnd.status_detail = "failed", detail[:1000]
    ev = session.get(m.Evaluation, rnd.evaluation_id)
    audit.record(
        session,
        action="feedback.processing_failed",
        entity="feedback_round",
        entity_id=rnd.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_kind="system",
        data={"detail": rnd.status_detail},
    )
    session.commit()


def _extract(data: bytes, dest: Path, deps: PipelineDeps, *, partial_ok: bool) -> Tree:
    s = deps.settings
    try:
        res = safe_extract(
            io.BytesIO(data), dest, max_bytes=s.snapshot_max_bytes, max_files=s.snapshot_max_files,
            partial_ok=partial_ok,
        )  # fmt: skip
    except UnsafeArchive as exc:
        raise Stop(f"snapshot rejected by the safe extractor: {exc}") from None
    return Tree(res.root, res.files)


def _pin_part2(session: Session, rnd: m.FeedbackRound, owner: str, repo: str, deps: PipelineDeps) -> bytes:
    """Pin and store the Part 2 snapshot once; reprocessing reuses it."""
    if rnd.part2_object_key:
        return deps.blobs.get(rnd.part2_object_key)
    s = deps.settings
    sub = session.get(m.Submission, session.get(m.Evaluation, rnd.evaluation_id).submission_id)
    try:
        _, sha = deps.github.pin(owner, repo, rnd.replied_at)
        shas = {c.sha for c in deps.github.commits(owner, repo, sha, limit=s.snapshot_max_commits, details=0)}
        tar = deps.github.tarball(
            owner, repo, sha, max_bytes=s.snapshot_max_bytes, deadline_s=s.snapshot_timeout_s
        )
    except RepoUnavailable as exc:
        raise Stop(f"could not snapshot the Part 2 commit of {sub.repo_url}: {exc}") from None
    key = f"snapshots/{sub.id}/part2/{sha}.tar.gz"
    deps.blobs.put(key, tar.data, "application/gzip")
    rnd.part2_commit_sha, rnd.part2_object_key, rnd.part2_truncated = sha, key, tar.truncated
    # Part 1 must still be in the history. If it isn't, the reviewer is told; it is not penalised.
    rnd.history_rewritten = sha != rnd.part1_commit_sha and rnd.part1_commit_sha not in shas
    session.commit()
    return tar.data


def _run(session: Session, rnd: m.FeedbackRound, deps: PipelineDeps) -> None:
    ev = session.get(m.Evaluation, rnd.evaluation_id)
    sub = session.get(m.Submission, ev.submission_id)
    inv = session.get(m.Invitation, sub.invitation_id)
    if inv.status == "withdrawn":
        raise Stop("candidate withdrew; processing stopped")
    candidate = session.get(m.Candidate, inv.candidate_id)
    match = GITHUB_REPO.fullmatch(sub.repo_url)
    if match is None:
        raise Stop("stored repo URL is not a GitHub repository URL")
    owner, repo = match.group(1), match.group(2)
    part1 = session.scalar(select(m.RepoSnapshot).where(m.RepoSnapshot.submission_id == sub.id))
    if part1 is None:
        raise Stop("the Part 1 snapshot is missing")

    part2_data = _pin_part2(session, rnd, owner, repo, deps)
    with tempfile.TemporaryDirectory(prefix="renewz-fb-") as tmp:
        before = _extract(
            deps.blobs.get(part1.object_key), Path(tmp) / "p1", deps, partial_ok=part1.truncated
        )
        after = _extract(part2_data, Path(tmp) / "p2", deps, partial_ok=rnd.part2_truncated)
        diff_items = diff_trees(before, after)

    comments = fb.comments_of(session, rnd)
    drafts = reply_items(comments, rnd.learning_note or {}) + diff_items
    if rnd.history_rewritten:
        diff_items[0].features["history_rewritten"] = True
        diff_items[
            0
        ].excerpt += "\nPart 1 commit is not in the Part 2 history (rewritten); compared the two snapshots."

    # Replace earlier feedback evidence (and any citations of it), then number on from the last ref.
    old = list(
        session.scalars(
            select(m.EvidenceItem).where(
                m.EvidenceItem.evaluation_id == ev.id, m.EvidenceItem.source.in_(FEEDBACK_SOURCES)
            )
        )
    )
    old_ids = [e.id for e in old]
    for c in session.scalars(
        select(m.DimensionEvidence).where(m.DimensionEvidence.evidence_item_id.in_(old_ids))
    ):
        session.delete(c)
    for e in old:
        session.delete(e)
    session.flush()
    refs = session.scalars(select(m.EvidenceItem.ref).where(m.EvidenceItem.evaluation_id == ev.id))
    next_n = max((int(r[1:]) for r in refs), default=0) + 1
    redact = Redactor.for_candidate(candidate.display_name, candidate.email, owner)
    for n, d in enumerate(drafts, next_n):
        session.add(
            m.EvidenceItem(
                submission_id=sub.id,
                evaluation_id=ev.id,
                ref=f"E{n}",
                source=d.source,
                pointer=redact(d.pointer),
                excerpt=redact(d.excerpt),
                features=redact.apply(d.features),
            )  # fmt: skip
        )
    injected = list(_scan_injection({f"submission:{d.pointer}": d.excerpt for d in drafts}))
    if injected:
        session.add(
            m.Flag(
                evaluation_id=ev.id,
                kind="prompt_injection_detected",
                detail=redact(
                    "Text aimed at an automated grader in the feedback round: " + ", ".join(injected)
                ),
            )
        )
        ev.report_flags = sorted(set(ev.report_flags or []) | {"prompt_injection_detected"})
    session.flush()

    _rescore_learning(session, ev, deps)
    rnd.status, rnd.status_detail = "processed", None
    audit.record(
        session,
        action="feedback.processed",
        entity="feedback_round",
        entity_id=rnd.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_kind="system",
        data={"evaluation_id": str(ev.id), "part2_commit_sha": rnd.part2_commit_sha},
    )
    session.commit()


def _rescore_learning(session: Session, ev: m.Evaluation, deps: PipelineDeps) -> None:
    """New written Learning proposal. A decision made before the reply goes back to pending."""
    fw = load_framework(ev.framework_version)
    asg = get_assignment(ev.assignment_id, ev.assignment_version)
    items = sorted(
        session.scalars(select(m.EvidenceItem).where(m.EvidenceItem.evaluation_id == ev.id)),
        key=lambda e: int(e.ref[1:]),
    )
    ensure_prompt_version(session, READINESS_SCORE, DimensionProposal.model_json_schema())
    views = [EvidenceView(i.ref, i.source, i.pointer, i.excerpt, i.features) for i in items]
    outcome = score_readiness(deps.gateway, fw, asg, "learning", views)
    rows = llm_calls.persist(session, outcome.records, evaluation_id=ev.id, blobs=deps.blobs)
    score = session.scalar(
        select(m.DimensionScore).where(
            m.DimensionScore.evaluation_id == ev.id, m.DimensionScore.dimension == "learning"
        )
    )
    was_decided = score.decision != "pending"
    score.proposed_status, score.proposed_level = outcome.status, outcome.level
    score.proposed_confidence, score.proposed_rationale = outcome.confidence, outcome.rationale
    score.limitations = outcome.limitations
    score.llm_call_id = rows[-1].id if rows else None
    score.final_status = score.final_level = score.final_confidence = None
    score.decision = "pending"
    for c in session.scalars(
        select(m.DimensionEvidence).where(
            m.DimensionEvidence.dimension_score_id == score.id, m.DimensionEvidence.origin == "llm"
        )
    ):
        session.delete(c)
    session.flush()
    by_ref = {i.ref: i for i in items}
    for c in outcome.citations:
        session.add(
            m.DimensionEvidence(
                dimension_score_id=score.id, evidence_item_id=by_ref[c.ref].id, note=c.note, origin="llm"
            )
        )
    audit.record(
        session,
        action="feedback.learning_reproposed",
        entity="dimension_score",
        entity_id=score.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_kind="system",
        data={"evaluation_id": str(ev.id), "previous_decision_reset": was_decided},
    )
