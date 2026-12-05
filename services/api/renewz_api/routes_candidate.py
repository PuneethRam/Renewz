"""Candidate portal API. Authenticated only by the invitation token in the path."""

from __future__ import annotations

from fastapi import APIRouter

from renewz_api.deps import Db, Queue
from renewz_core import candidates as svc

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


@router.post("/withdraw")
def withdraw(token: str, db: Db) -> dict:
    inv = svc.resolve(db, token)
    svc.withdraw(db, inv)
    db.commit()
    return {"status": inv.status}
