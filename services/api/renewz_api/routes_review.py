"""Human review, report release, capability reports and comparison.

Reviewers and employer admins review; only employer admins release. Released reports are
visible to every org member. There is deliberately no endpoint that sorts or filters by score.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response

from renewz_api.deps import ANY_MEMBER, EMPLOYER_ADMIN, Db, Llm, Queue, User, require_member
from renewz_core import audit, feedback, feedback_copy, live_session, reports, review
from renewz_core import evaluations as evs
from renewz_core import models as m
from renewz_core import roles as roles_svc

router = APIRouter(tags=["review"])

REVIEWERS = ("employer_admin", "reviewer")


def _evaluation(db, user, evaluation_id: uuid.UUID, roles: tuple[str, ...]) -> tuple[m.Evaluation, uuid.UUID]:
    ev = evs.get(db, evaluation_id)
    org_id = evs.org_id_of(db, ev)
    require_member(db, user, org_id, roles)
    return ev, org_id


@router.get("/review/queue")
def review_queue(db: Db, user: User, org_id: Annotated[uuid.UUID, Query()]) -> list[dict]:
    require_member(db, user, org_id, REVIEWERS)
    return review.queue(db, org_id)


@router.get("/review/{evaluation_id}")
def workbench(evaluation_id: uuid.UUID, db: Db, user: User) -> dict:
    ev, org_id = _evaluation(db, user, evaluation_id, REVIEWERS)
    audit.record(
        db, action="review.viewed", entity="evaluation", entity_id=ev.id, org_id=org_id, actor_id=user.id
    )
    db.commit()
    return review.workbench_view(db, ev)


@router.post("/evaluations/{evaluation_id}/dimensions/{dimension}/decision")
def decide(evaluation_id: uuid.UUID, dimension: str, body: review.DecisionInput, db: Db, user: User) -> dict:
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    review.decide(db, ev, dimension, body, reviewer_id=user.id)
    db.commit()
    return review.workbench_view(db, ev)


@router.post("/evaluations/{evaluation_id}/live-notes", status_code=201)
def add_live_note(evaluation_id: uuid.UUID, body: review.LiveNoteInput, db: Db, user: User) -> dict:
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    note, item = review.add_live_note(db, ev, body, reviewer_id=user.id)
    db.commit()
    return {"id": note.id, "evidence_ref": item.ref}


@router.post("/evaluations/{evaluation_id}/feedback/draft")
def draft_feedback(evaluation_id: uuid.UUID, db: Db, user: User, gateway: Llm) -> dict:
    """AI draft of the three comments. The first draft locks the written-work Ownership proposal."""
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    feedback.draft(db, ev, gateway, reviewer_id=user.id)
    db.commit()
    return review.workbench_view(db, ev)


@router.put("/evaluations/{evaluation_id}/feedback")
def edit_feedback(evaluation_id: uuid.UUID, body: feedback.CommentsInput, db: Db, user: User) -> dict:
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    feedback.update(db, ev, body, reviewer_id=user.id)
    db.commit()
    return review.workbench_view(db, ev)


@router.post("/evaluations/{evaluation_id}/feedback/send")
def send_feedback(evaluation_id: uuid.UUID, db: Db, user: User) -> dict:
    """Make the comments visible in the candidate's portal and open the 48-hour reply window."""
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    feedback.send(db, ev, reviewer_id=user.id)
    db.commit()
    return review.workbench_view(db, ev)


@router.post("/evaluations/{evaluation_id}/feedback/retry")
def retry_feedback(evaluation_id: uuid.UUID, db: Db, user: User, queue: Queue) -> dict:
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    rnd = feedback.retry(db, ev, reviewer_id=user.id)
    db.commit()
    queue.feedback(rnd.id)
    return review.workbench_view(db, ev)


@router.post("/evaluations/{evaluation_id}/live-session/prepare")
def prepare_live_session(evaluation_id: uuid.UUID, db: Db, user: User, gateway: Llm) -> dict:
    """Lock the written-work Learning proposal and choose the Step 2 row (AI suggestion)."""
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    live_session.prepare(db, ev, gateway, reviewer_id=user.id)
    db.commit()
    return review.workbench_view(db, ev)


@router.put("/evaluations/{evaluation_id}/live-session/step2")
def set_step2_row(evaluation_id: uuid.UUID, body: live_session.Step2Input, db: Db, user: User) -> dict:
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    live_session.set_step2(db, ev, body, reviewer_id=user.id)
    db.commit()
    return review.workbench_view(db, ev)


@router.get("/evaluations/{evaluation_id}/live-session/next-month-file")
def next_month_file(evaluation_id: uuid.UUID, db: Db, user: User) -> Response:
    """The Step 3 data file, for the interviewer to paste into the call. Never in the candidate portal."""
    ev, org_id = _evaluation(db, user, evaluation_id, REVIEWERS)
    name, media_type, data = live_session.next_month_file(db, ev)
    audit.record(
        db, action="live_session.file_downloaded", entity="evaluation", entity_id=ev.id,
        org_id=org_id, actor_id=user.id,
    )  # fmt: skip
    db.commit()
    return Response(
        data, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{name}"'}
    )


@router.post("/evaluations/{evaluation_id}/live-session/notes")
def record_live_notes(
    evaluation_id: uuid.UUID, body: live_session.LiveNotesInput, db: Db, user: User, gateway: Llm
) -> dict:
    """Store the interviewer's notes as LS1-LS4 evidence and draft the live levels from them."""
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    live_session.record_notes(db, ev, body, gateway, reviewer_id=user.id)
    db.commit()
    return review.workbench_view(db, ev)


@router.post("/evaluations/{evaluation_id}/live-session/draft-scores")
def redraft_live_scores(evaluation_id: uuid.UUID, db: Db, user: User, gateway: Llm) -> dict:
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    live_session.draft_scores(db, ev, gateway, reviewer_id=user.id)
    db.commit()
    return review.workbench_view(db, ev)


@router.post("/evaluations/{evaluation_id}/live-session/lock")
def lock_live_scores(evaluation_id: uuid.UUID, body: live_session.LockInput, db: Db, user: User) -> dict:
    """Lock the live levels; they become the readiness proposal for the final decision."""
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    live_session.lock(db, ev, body, reviewer_id=user.id)
    db.commit()
    return review.workbench_view(db, ev)


@router.put("/evaluations/{evaluation_id}/candidate-feedback")
def save_candidate_feedback(
    evaluation_id: uuid.UUID, body: feedback_copy.FeedbackCopyInput, db: Db, user: User
) -> dict:
    """The reviewer's personal feedback for the candidate's own copy. Editable until release."""
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    feedback_copy.save(db, ev, body, reviewer_id=user.id)
    db.commit()
    return review.workbench_view(db, ev)


@router.post("/evaluations/{evaluation_id}/approve")
def approve(evaluation_id: uuid.UUID, db: Db, user: User) -> dict:
    ev, _ = _evaluation(db, user, evaluation_id, REVIEWERS)
    review.approve(db, ev, reviewer_id=user.id)
    db.commit()
    return review.workbench_view(db, ev)


@router.post("/evaluations/{evaluation_id}/release")
def release(evaluation_id: uuid.UUID, db: Db, user: User) -> dict:
    ev, _ = _evaluation(db, user, evaluation_id, EMPLOYER_ADMIN)
    review.release(db, ev, actor_id=user.id)
    db.commit()
    return evs.summary(ev)


@router.get("/reports/{evaluation_id}")
def get_report(evaluation_id: uuid.UUID, db: Db, user: User) -> dict:
    ev = evs.get(db, evaluation_id)
    org_id = evs.org_id_of(db, ev)
    # Before release only the people who can release it (and reviewers) may preview it.
    require_member(db, user, org_id, ANY_MEMBER if ev.status == "released" else REVIEWERS)
    report = reports.build(db, ev)
    audit.record(
        db, action="report.viewed", entity="evaluation", entity_id=ev.id, org_id=org_id, actor_id=user.id
    )
    db.commit()
    return report


@router.get("/roles/{role_id}/released")
def released(role_id: uuid.UUID, db: Db, user: User) -> list[dict]:
    role = roles_svc.get_role(db, role_id)
    require_member(db, user, role.org_id, ANY_MEMBER)
    return reports.released_for_role(db, role)


@router.get("/roles/{role_id}/compare")
def compare(
    role_id: uuid.UUID, db: Db, user: User, evaluation_ids: Annotated[str, Query(min_length=1)]
) -> dict:
    role = roles_svc.get_role(db, role_id)
    require_member(db, user, role.org_id, ANY_MEMBER)
    try:
        ids = [uuid.UUID(s) for s in evaluation_ids.split(",") if s.strip()]
    except ValueError:
        raise HTTPException(422, "evaluation_ids must be comma-separated UUIDs") from None
    out = reports.compare(db, role, ids)
    audit.record(
        db,
        action="report.compared",
        entity="job_role",
        entity_id=role.id,
        org_id=role.org_id,
        actor_id=user.id,
        data={"evaluation_ids": [str(i) for i in ids]},
    )
    db.commit()
    return out
