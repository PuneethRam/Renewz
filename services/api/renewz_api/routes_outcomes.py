"""After the hire: mark a released candidate as hired and record the 30/60/90-day check-ins.

Employer admins record; employer admins and viewers can read. Reviewers and candidates never see
check-ins. There is deliberately no endpoint that sorts or filters hires by score.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from renewz_api.deps import EMPLOYER_ADMIN, Db, User, require_member
from renewz_core import audit, outcomes
from renewz_core import evaluations as evs

router = APIRouter(tags=["outcomes"])

EMPLOYER = ("employer_admin", "employer_viewer")


@router.get("/evaluations/{evaluation_id}/outcome")
def outcome(evaluation_id: uuid.UUID, db: Db, user: User) -> dict | None:
    ev = evs.get(db, evaluation_id)
    require_member(db, user, evs.org_id_of(db, ev), EMPLOYER)
    return outcomes.view(db, ev)


@router.post("/evaluations/{evaluation_id}/hire", status_code=201)
def mark_hired(evaluation_id: uuid.UUID, body: outcomes.HireInput, db: Db, user: User) -> dict | None:
    ev = evs.get(db, evaluation_id)
    require_member(db, user, evs.org_id_of(db, ev), EMPLOYER_ADMIN)
    outcomes.mark_hired(db, ev, body, actor_id=user.id)
    db.commit()
    return outcomes.view(db, ev)


@router.post("/evaluations/{evaluation_id}/checkins/{day}", status_code=201)
def record_checkin(
    evaluation_id: uuid.UUID, day: int, body: outcomes.CheckinInput, db: Db, user: User
) -> dict | None:
    ev = evs.get(db, evaluation_id)
    require_member(db, user, evs.org_id_of(db, ev), EMPLOYER_ADMIN)
    outcomes.record_checkin(db, ev, day, body, actor_id=user.id)
    db.commit()
    return outcomes.view(db, ev)


@router.get("/orgs/{org_id}/outcomes")
def org_outcomes(org_id: uuid.UUID, db: Db, user: User) -> dict:
    require_member(db, user, org_id, EMPLOYER_ADMIN)
    out = outcomes.for_org(db, org_id)
    audit.record(
        db, action="outcomes.viewed", entity="org", entity_id=org_id, org_id=org_id, actor_id=user.id
    )
    db.commit()
    return out
