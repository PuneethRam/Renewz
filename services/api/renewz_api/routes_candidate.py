"""Candidate portal API. Authenticated only by the invitation token in the path."""

from __future__ import annotations

from fastapi import APIRouter

from renewz_api.deps import Db, Queue
from renewz_core import audit, feedback, reports
from renewz_core import candidates as svc
from renewz_core import evaluations as evs
from renewz_core.errors import NotFound

router = APIRouter(prefix="/c/{token}", tags=["candidate"])


@router.get("")
def portal(token: str, db: Db) -> dict:
    inv = svc.resolve(db, token)
    db.commit()  # persists an expiry transition, if any
    return svc.portal_view(db, inv)


@router.post("/consent")
def consent(token: str, body: svc.ConsentInput, db: Db) -> dict:
    inv = svc.resolve(db, token)
    svc.give_consent(db, inv, body)
    db.commit()
    return svc.portal_view(db, inv)


@router.post("/submission", status_code=201)
def submit(token: str, body: svc.SubmissionInput, db: Db, queue: Queue) -> dict:
    inv = svc.resolve(db, token)
    sub, ev = svc.submit(db, inv, body)
    db.commit()
    queue.evaluation(ev.id)  # best effort; the worker sweep catches anything missed
    return {"id": sub.id, "repo_url": sub.repo_url, "submitted_at": sub.submitted_at, "status": inv.status}


@router.post("/feedback-reply")
def feedback_reply(token: str, body: feedback.ReplyInput, db: Db, queue: Queue) -> dict:
    """Part 2: replies to the three comments and the learning note. New commits go on the same repo."""
    inv = svc.resolve(db, token)
    rnd = feedback.reply(db, inv, body)
    db.commit()
    queue.feedback(rnd.id)  # best effort; the worker sweep catches anything missed
    return svc.portal_view(db, inv)


@router.post("/withdraw")
def withdraw(token: str, db: Db) -> dict:
    inv = svc.resolve(db, token)
    svc.withdraw(db, inv)
    db.commit()
    return {"status": inv.status}


@router.get("/report")
def report(token: str, db: Db) -> dict:
    """The candidate's own released report (fairness §8 default: candidates see their report)."""
    inv = svc.resolve(db, token)
    sub = svc.submission_of(db, inv)
    ev = evs.for_submission(db, sub.id) if sub else None
    if ev is None or ev.status != "released" or inv.status == "withdrawn":
        raise NotFound("no released report for this invitation")
    out = reports.build(db, ev, for_candidate=True)
    audit.record(
        db,
        action="report.viewed",
        entity="evaluation",
        entity_id=ev.id,
        org_id=evs.org_id_of(db, ev),
        actor_kind="candidate",
    )
    db.commit()
    return out
