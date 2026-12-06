"""Candidate portal (`/c/{token}`): brief, consent, submission, withdrawal.

Consent is explicit and recorded before any submission data is accepted (fairness
§6). Withdrawal is always available and needs no reason. A submission creates a
`queued` evaluation in the same transaction; the API then hands it to the worker.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from renewz_core import audit, evaluations, feedback
from renewz_core import models as m
from renewz_core.auth import hash_invite_token
from renewz_core.content import get_assignment, load_notice
from renewz_core.errors import Conflict, Gone, Invalid, NotFound

NOTICE_VERSION = "1.0.0"
OPEN_STATUSES = ("invited", "started")
GITHUB_REPO = re.compile(r"https://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100})")
WRITEUP_MIN, WRITEUP_MAX, ANSWER_MAX = 50, 20_000, 5_000

ConsentPurpose = Literal["assessment", "retention"]  # fairness self-ID waits for counsel review


class ConsentInput(BaseModel):
    purpose: ConsentPurpose
    granted: bool
    notice_version: str


class SubmissionInput(BaseModel):
    repo_url: str = Field(max_length=300)
    writeup_md: str
    followup_answers: dict[str, str] = Field(default_factory=dict)
    confirms_decisions_and_ai_usage: bool


def normalise_repo_url(url: str) -> str:
    """Public GitHub repos only in v1. Returns `https://github.com/<owner>/<repo>`."""
    u = url.strip().removesuffix("/").removesuffix(".git")
    match = GITHUB_REPO.fullmatch(u)
    if match is None or match.group(2) in (".", ".."):
        raise Invalid("repo_url must look like https://github.com/<owner>/<repo>")
    return f"https://github.com/{match.group(1)}/{match.group(2)}"


def resolve(session: Session, token: str, *, now: datetime | None = None) -> m.Invitation:
    inv = session.scalar(select(m.Invitation).where(m.Invitation.token_hash == hash_invite_token(token)))
    if inv is None:
        raise NotFound("invitation not found")
    if inv.status in OPEN_STATUSES and inv.expires_at <= (now or datetime.now(UTC)):
        inv.status = "expired"
        session.flush()
    return inv


def _org_id(session: Session, inv: m.Invitation):
    return session.get(m.Candidate, inv.candidate_id).org_id


def _consents(session: Session, inv: m.Invitation) -> dict[str, bool]:
    """Latest decision per purpose (records are append-only)."""
    latest: dict[str, bool] = {}
    for rec in session.scalars(
        select(m.ConsentRecord)
        .where(m.ConsentRecord.invitation_id == inv.id)
        .order_by(m.ConsentRecord.created_at, m.ConsentRecord.id)
    ):
        latest[rec.purpose] = rec.granted
    return latest


def _followups(session: Session, ra: m.RoleAssignment) -> list[dict]:
    rows = {
        q.id: q
        for q in session.scalars(select(m.FollowupQuestion).where(m.FollowupQuestion.id.in_(ra.followup_ids)))
    }
    return [{"id": str(fid), "text": rows[fid].text} for fid in ra.followup_ids]


def portal_view(session: Session, inv: m.Invitation) -> dict:
    """What the candidate sees. Contains no scores and nothing about other candidates."""
    ra = session.get(m.RoleAssignment, inv.role_assignment_id)
    av = session.get(m.AssignmentVersion, ra.assignment_version_id)
    asg = get_assignment(av.assignment.code, av.version)
    role = session.get(m.JobRole, session.get(m.RoleConfigVersion, ra.role_config_version_id).job_role_id)
    org = session.get(m.Org, role.org_id)
    notice = load_notice("assessment", NOTICE_VERSION)
    sub = submission_of(session, inv)
    return {
        "status": inv.status,
        "expires_at": inv.expires_at,
        "employer": org.name,
        "role_title": role.title,
        "assignment": {
            "code": asg.code,
            "version": asg.version,
            "title": asg.title,
            "time_box_minutes": asg.time_box_minutes,
            "brief_md": asg.brief_md,
        },
        "followups": _followups(session, ra),
        "notice": {"version": notice.version, "body_md": notice.body_md},
        "consents": _consents(session, inv),
        "submitted_at": sub.submitted_at if sub else None,
        "report_released": _report_released(session, sub),
        "feedback": feedback.candidate_view(session, inv),
    }


def _report_released(session: Session, sub: m.Submission | None) -> bool:
    if sub is None:
        return False
    ev = evaluations.for_submission(session, sub.id)
    return ev is not None and ev.status == "released"


def submission_of(session: Session, inv: m.Invitation) -> m.Submission | None:
    return session.scalar(select(m.Submission).where(m.Submission.invitation_id == inv.id))


def _require_open(inv: m.Invitation) -> None:
    if inv.status == "expired":
        raise Gone("this invitation has expired")
    if inv.status not in OPEN_STATUSES:
        raise Conflict(f"invitation is {inv.status}")


def give_consent(session: Session, inv: m.Invitation, data: ConsentInput) -> None:
    _require_open(inv)
    if data.notice_version != NOTICE_VERSION:
        raise Conflict(f"the notice has changed; please read version {NOTICE_VERSION}")
    if data.purpose == "assessment" and not data.granted:
        raise Invalid("to stop taking part, withdraw instead")
    session.add(
        m.ConsentRecord(
            invitation_id=inv.id,
            purpose=data.purpose,
            granted=data.granted,
            notice_version=data.notice_version,
        )
    )
    if data.purpose == "assessment":
        inv.status = "started"
    session.flush()
    audit.record(
        session,
        action="consent.recorded",
        entity="invitation",
        entity_id=inv.id,
        org_id=_org_id(session, inv),
        actor_kind="candidate",
        data={"purpose": data.purpose, "granted": data.granted, "notice_version": data.notice_version},
    )


def submit(session: Session, inv: m.Invitation, data: SubmissionInput) -> tuple[m.Submission, m.Evaluation]:
    _require_open(inv)
    if inv.status != "started" or not _consents(session, inv).get("assessment"):
        raise Conflict("consent to the assessment notice before submitting")
    errors = []
    repo_url = normalise_repo_url(data.repo_url)
    if not WRITEUP_MIN <= len(data.writeup_md.strip()) <= WRITEUP_MAX:
        errors.append(f"write-up must be {WRITEUP_MIN}-{WRITEUP_MAX} characters")
    if not data.confirms_decisions_and_ai_usage:
        errors.append("confirm that the repo includes DECISIONS.md and AI_USAGE.md (or equivalent notes)")
    ra = session.get(m.RoleAssignment, inv.role_assignment_id)
    expected = {str(f) for f in ra.followup_ids}
    answers = {k: v.strip() for k, v in data.followup_answers.items()}
    if set(answers) != expected or any(not v for v in answers.values()):
        errors.append("answer every follow-up question")
    if any(len(v) > ANSWER_MAX for v in answers.values()):
        errors.append(f"each follow-up answer must be at most {ANSWER_MAX} characters")
    if errors:
        raise Invalid(errors)
    sub = m.Submission(
        invitation_id=inv.id, repo_url=repo_url, writeup_md=data.writeup_md.strip(), followup_answers=answers
    )
    session.add(sub)
    inv.status = "submitted"
    session.flush()
    audit.record(
        session,
        action="submission.created",
        entity="submission",
        entity_id=sub.id,
        org_id=_org_id(session, inv),
        actor_kind="candidate",
        data={"repo_url": repo_url},
    )
    ev = evaluations.create_for_submission(session, sub)
    return sub, ev


def withdraw(session: Session, inv: m.Invitation) -> None:
    """Allowed at any stage, including after submission. Idempotent."""
    if inv.status == "withdrawn":
        return
    session.add(
        m.ConsentRecord(
            invitation_id=inv.id, purpose="assessment", granted=False, notice_version=NOTICE_VERSION
        )
    )
    inv.status = "withdrawn"
    session.flush()
    audit.record(
        session,
        action="invitation.withdrawn",
        entity="invitation",
        entity_id=inv.id,
        org_id=_org_id(session, inv),
        actor_kind="candidate",
    )
