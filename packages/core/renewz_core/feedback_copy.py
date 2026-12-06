"""The candidate's own feedback copy (startup-readiness build, step 4).

The candidate sees it with their released report. It has three parts:

- **From the reviewer:** one "what you did well" and one "what to work on next" per readiness
  dimension, written by a person before release. No AI draft: this is the one place where the
  candidate hears from a human directly. A readiness evaluation cannot be released without it.
- **What the next level looks like:** the framework's written-work anchor one level above the final
  level, so the candidate can see what "better" means on this scale.
- **The feedback round:** the three comments they received and their own replies.

Never included: evidence labels (E3), interviewer notes, expected-response notes, flags or anything
about hours, reply speed or timing.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from renewz_core import READINESS_DIMENSIONS, audit, evaluations, feedback
from renewz_core import models as m
from renewz_core.content import ReadinessKey, load_framework
from renewz_core.errors import Conflict, Invalid

EDITABLE = ("proposed", "in_review", "approved")
NOTE = (
    "Your own copy of the feedback from this assessment. It describes what you did in this one piece of "
    "work and how to grow from it; it is not a verdict on you."
)


class FeedbackItem(BaseModel):
    did_well: str = Field(max_length=1500)
    work_on: str = Field(max_length=1500)

    @field_validator("did_well", "work_on")
    @classmethod
    def _text(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("write a sentence or two")
        if feedback.EVIDENCE_REF.search(v):
            raise ValueError("refer to the work itself; the candidate cannot see evidence labels like E3")
        return v


class FeedbackCopyInput(BaseModel):
    items: dict[ReadinessKey, FeedbackItem]


def _row(session: Session, ev: m.Evaluation) -> m.CandidateFeedback | None:
    return session.scalar(select(m.CandidateFeedback).where(m.CandidateFeedback.evaluation_id == ev.id))


def required(ev: m.Evaluation) -> bool:
    return bool(load_framework(ev.framework_version).readiness_dimensions)


def release_blocker(session: Session, ev: m.Evaluation) -> str | None:
    if required(ev) and _row(session, ev) is None:
        return "write the candidate's feedback (what they did well, what to work on) before releasing"
    return None


def save(session: Session, ev: m.Evaluation, data: FeedbackCopyInput, *, reviewer_id: uuid.UUID) -> None:
    if not required(ev):
        raise Conflict("this framework has no readiness dimensions, so there is no feedback copy to write")
    if ev.status not in EDITABLE:
        raise Conflict(f"evaluation is {ev.status}; the feedback copy can be edited only before release")
    missing = [d for d in READINESS_DIMENSIONS if d not in data.items]
    if missing:
        raise Invalid(f"feedback needed for: {', '.join(missing)}")
    items = {d: data.items[d].model_dump() for d in READINESS_DIMENSIONS}
    row = _row(session, ev)
    if row is None:
        session.add(m.CandidateFeedback(evaluation_id=ev.id, items=items, written_by=reviewer_id))
    else:
        row.items, row.written_by = items, reviewer_id
    session.flush()
    audit.record(
        session,
        action="candidate_feedback.saved",
        entity="evaluation",
        entity_id=ev.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_id=reviewer_id,
    )


def reviewer_view(session: Session, ev: m.Evaluation) -> dict | None:
    if not required(ev):
        return None
    row = _row(session, ev)
    return {
        "items": row.items if row else None,
        "updated_at": row.updated_at if row else None,
        "editable": ev.status in EDITABLE,
        "required_for_release": True,
    }


def candidate_copy(session: Session, ev: m.Evaluation, readiness: list[dict]) -> dict | None:
    """Built from the released report's readiness entries; see the module docstring for what is left out."""
    fw = load_framework(ev.framework_version)
    if not fw.readiness_dimensions:
        return None
    row = _row(session, ev)
    items = row.items if row else {}

    def entry(p: dict) -> dict:
        level, dim = p["level"], fw.readiness(p["dimension"])
        nxt = level + 1 if p["status"] == "scored" and level < 5 else None
        return {
            "dimension": p["dimension"],
            "name": p["name"],
            "status": p["status"],
            "level": level,
            "level_label": p["level_label"],
            "did_well": items.get(p["dimension"], {}).get("did_well"),
            "work_on": items.get(p["dimension"], {}).get("work_on"),
            "next_level": None
            if nxt is None
            else {"level": nxt, "label": fw.scale[nxt]["label"], "looks_like": dim.written_anchors[nxt]},
        }

    rnd = feedback.round_for(session, ev)
    sent = rnd is not None and rnd.sent_at is not None
    return {
        "note": NOTE,
        "readiness": [entry(p) for p in readiness],
        "feedback_round": None
        if not sent
        else {
            "comments": [
                {
                    "ordinal": i,
                    "label": feedback.KIND_LABELS[c.kind],
                    "body_md": c.body_md,
                    "reply_md": c.reply_md,
                }
                for i, c in enumerate(feedback.comments_of(session, rnd), 1)
            ],
            "learning_note": rnd.learning_note,
        },
    }
