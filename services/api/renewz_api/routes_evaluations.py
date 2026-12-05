"""Evaluations: anonymised proposals and evidence for org members; reruns for employer admins.

There is deliberately no endpoint that lists, sorts or filters evaluations by score.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from renewz_api.deps import ANY_MEMBER, EMPLOYER_ADMIN, Db, Queue, User, require_member
from renewz_core import audit
from renewz_core import evaluations as svc
from renewz_core import models as m

router = APIRouter(prefix="/evaluations", tags=["evaluations"])


def _evaluation(db, user, evaluation_id: uuid.UUID, roles: tuple[str, ...]) -> tuple[m.Evaluation, uuid.UUID]:
    ev = svc.get(db, evaluation_id)
    org_id = svc.org_id_of(db, ev)
    require_member(db, user, org_id, roles)
    return ev, org_id


@router.get("/{evaluation_id}")
def get_evaluation(evaluation_id: uuid.UUID, db: Db, user: User) -> dict:
    ev, org_id = _evaluation(db, user, evaluation_id, ANY_MEMBER)
    audit.record(
        db, action="evaluation.viewed", entity="evaluation", entity_id=ev.id, org_id=org_id, actor_id=user.id
    )
    db.commit()
    return svc.view(db, ev)


@router.get("/{evaluation_id}/evidence")
def get_evidence(evaluation_id: uuid.UUID, db: Db, user: User) -> list[dict]:
    ev, _ = _evaluation(db, user, evaluation_id, ANY_MEMBER)
    return svc.evidence_view(db, ev)


@router.post("/{evaluation_id}/rerun", status_code=202)
def rerun(evaluation_id: uuid.UUID, db: Db, user: User, queue: Queue) -> dict:
    ev, _ = _evaluation(db, user, evaluation_id, EMPLOYER_ADMIN)
    svc.request_rerun(db, ev, actor_id=user.id)
    db.commit()
    queue.evaluation(ev.id)
    return svc.summary(ev)
