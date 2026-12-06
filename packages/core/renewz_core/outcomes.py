"""After the hire: the 30/60/90-day check-in (startup-readiness build, step 4).

An employer admin marks a released candidate as hired, with their start date. That pins the
check-in form (`content/checkins/`) and opens one check-in per checkpoint (day 30, 60 and 90 by
default), each from a week before its due date. The hiring manager rates Ownership and Learning
at work on the form's anchors (the same 1-5 scale and definitions the assessment used), or says
"not seen enough yet", with one concrete example per rating.

Rules:
- Outcome data only. Check-ins are never shown to the candidate, never sent to an AI model, never
  change the released report and never feed a ranking. They exist so that, over time, we can check
  whether the assessment's readiness scores predict who works out.
- Append-only: a recorded check-in cannot be edited or deleted.
- Never measured: hours, availability, reply speed, personality, age. The form says so, and an
  example that talks about hours or weekends is refused.
- If the person has left the role, later check-ins close.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, timedelta

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from renewz_core import READINESS_DIMENSIONS, audit, evaluations
from renewz_core import models as m
from renewz_core.content import CheckinForm, checkin_form, checkin_form_for
from renewz_core.errors import Conflict, Invalid, NotFound

MAX_PAST_START = timedelta(days=365)
MAX_FUTURE_START = timedelta(days=180)
OVERDUE_AFTER = timedelta(days=14)


class HireInput(BaseModel):
    started_on: date


class RatingInput(BaseModel):
    level: int | None = Field(default=None, ge=1, le=5)  # None: not seen enough yet
    example: str = Field(default="", max_length=1500)


class CheckinInput(BaseModel):
    still_in_role: bool
    ownership: RatingInput | None = None
    learning: RatingInput | None = None


def form_view(form: CheckinForm) -> dict:
    return {
        "id": form.id,
        "version": form.version,
        "title": form.title,
        "purpose": form.purpose,
        "instructions": form.instructions,
        "never_ask": form.never_ask,
        "example_min_chars": form.example_min_chars,
        "questions": [
            {"key": q.key, "name": q.name, "question": q.question, "anchors": q.anchors}
            for q in form.questions
        ],
    }


def hire_for(session: Session, ev: m.Evaluation) -> m.Hire | None:
    return session.scalar(select(m.Hire).where(m.Hire.evaluation_id == ev.id))


def _checkins(session: Session, hire: m.Hire) -> dict[int, m.OutcomeCheckin]:
    rows = session.scalars(select(m.OutcomeCheckin).where(m.OutcomeCheckin.hire_id == hire.id))
    return {c.checkpoint_day: c for c in rows}


def mark_hired(
    session: Session, ev: m.Evaluation, data: HireInput, *, actor_id: uuid.UUID, today: date | None = None
) -> m.Hire:
    if ev.status != "released":
        raise Conflict(
            f"evaluation is {ev.status}; mark a candidate as hired only after their report is released"
        )
    form = checkin_form_for(ev.framework_version)
    if form is None:
        raise Conflict(f"framework {ev.framework_version} has no readiness check-in form")
    if hire_for(session, ev) is not None:
        raise Conflict("this candidate is already marked as hired")
    today = today or date.today()
    if not today - MAX_PAST_START <= data.started_on <= today + MAX_FUTURE_START:
        raise Invalid("the start date must be within the last year or the next 6 months")
    hire = m.Hire(
        evaluation_id=ev.id,
        started_on=data.started_on,
        checkin_form_id=form.id,
        checkin_form_version=form.version,
        recorded_by=actor_id,
    )
    session.add(hire)
    session.flush()
    audit.record(
        session,
        action="hire.recorded",
        entity="evaluation",
        entity_id=ev.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_id=actor_id,
        data={"started_on": data.started_on.isoformat(), "checkin_form": f"{form.id}@{form.version}"},
    )
    return hire


def _schedule(hire: m.Hire, form: CheckinForm, done: dict[int, m.OutcomeCheckin], today: date) -> list[dict]:
    left_at = min((d for d, c in done.items() if not c.still_in_role), default=None)
    out = []
    for day in form.checkpoints:
        due_on = hire.started_on + timedelta(days=day)
        opens_on = due_on - timedelta(days=form.opens_days_before)
        if day in done:
            status = "recorded"
        elif left_at is not None and day > left_at:
            status = "closed"
        elif today >= opens_on:
            status = "open"
        else:
            status = "upcoming"
        out.append(
            {
                "day": day,
                "due_on": due_on,
                "opens_on": opens_on,
                "status": status,
                "overdue": status == "open" and today > due_on + OVERDUE_AFTER,
            }
        )
    return out


def _example_errors(form: CheckinForm, name: str, rating: RatingInput) -> list[str]:
    example = rating.example.strip()
    errors = []
    if rating.level is not None and len(example) < form.example_min_chars:
        errors.append(
            f"{name}: give one concrete example from their work "
            f"(at least {form.example_min_chars} characters)"
        )
    banned = [
        t for t in form.example_banned_terms if re.search(rf"\b{re.escape(t)}\b", example, re.IGNORECASE)
    ]
    if banned:
        errors.append(
            f"{name}: describe what they did, not hours, availability or reply speed "
            f"(found: {', '.join(banned)})"
        )
    return errors


def record_checkin(
    session: Session,
    ev: m.Evaluation,
    day: int,
    data: CheckinInput,
    *,
    actor_id: uuid.UUID,
    today: date | None = None,
) -> m.OutcomeCheckin:
    hire = hire_for(session, ev)
    if hire is None:
        raise NotFound("this candidate is not marked as hired")
    form = checkin_form(hire.checkin_form_id, hire.checkin_form_version)
    if day not in form.checkpoints:
        raise NotFound(f"there is no day-{day} check-in; checkpoints are {form.checkpoints}")
    today = today or date.today()
    slot = next(s for s in _schedule(hire, form, _checkins(session, hire), today) if s["day"] == day)
    if slot["status"] == "recorded":
        raise Conflict(f"the day-{day} check-in is already recorded and cannot be changed")
    if slot["status"] == "closed":
        raise Conflict(
            f"an earlier check-in recorded that they left the role; the day-{day} check-in is closed"
        )
    if slot["status"] == "upcoming":
        raise Conflict(f"the day-{day} check-in opens on {slot['opens_on'].isoformat()}")

    ratings = {"ownership": data.ownership, "learning": data.learning}
    if data.still_in_role:
        missing = [k for k in READINESS_DIMENSIONS if ratings[k] is None]
        if missing:
            raise Invalid(f"rate {', '.join(missing)}, or choose 'not seen enough yet'")
        errors = [
            e for k in READINESS_DIMENSIONS for e in _example_errors(form, form.question(k).name, ratings[k])
        ]
        if errors:
            raise Invalid(errors)
    elif any(r is not None and r.level is not None for r in ratings.values()):
        raise Invalid("no ratings when they are no longer in the role")

    def rating(k: str) -> RatingInput:
        return (ratings[k] if data.still_in_role else None) or RatingInput()

    row = m.OutcomeCheckin(
        hire_id=hire.id,
        checkpoint_day=day,
        form_sha256=form.sha256,
        still_in_role=data.still_in_role,
        ownership_level=rating("ownership").level,
        learning_level=rating("learning").level,
        ownership_example=rating("ownership").example.strip(),
        learning_example=rating("learning").example.strip(),
        recorded_by=actor_id,
    )
    session.add(row)
    session.flush()
    audit.record(
        session,
        action="checkin.recorded",
        entity="evaluation",
        entity_id=ev.id,
        org_id=evaluations.org_id_of(session, ev),
        actor_id=actor_id,
        data={"day": day, "still_in_role": data.still_in_role},
    )
    return row


def _final_levels(session: Session, ev: m.Evaluation) -> dict[str, int | None]:
    rows = session.scalars(
        select(m.DimensionScore).where(
            m.DimensionScore.evaluation_id == ev.id, m.DimensionScore.dimension.in_(READINESS_DIMENSIONS)
        )
    )
    return {s.dimension: s.final_level if s.final_status == "scored" else None for s in rows}


def _checkin_view(c: m.OutcomeCheckin) -> dict:
    return {
        "recorded_at": c.created_at,
        "still_in_role": c.still_in_role,
        "ownership": {"level": c.ownership_level, "example": c.ownership_example},
        "learning": {"level": c.learning_level, "example": c.learning_example},
    }


def view(session: Session, ev: m.Evaluation, *, today: date | None = None) -> dict | None:
    """The employer's "after the hire" panel for one report, or None when the framework has no form."""
    hire = hire_for(session, ev)
    form = (
        checkin_form(hire.checkin_form_id, hire.checkin_form_version)
        if hire
        else checkin_form_for(ev.framework_version)
    )
    if form is None:
        return None
    out = {
        "form": form_view(form),
        "can_mark_hired": hire is None and ev.status == "released",
        "hire": None,
        "checkpoints": [],
        "assessed": _final_levels(session, ev),
    }
    if hire is None:
        return out
    done = _checkins(session, hire)
    out["hire"] = {"started_on": hire.started_on, "recorded_at": hire.created_at}
    out["checkpoints"] = [
        s | {"checkin": _checkin_view(done[s["day"]]) if s["day"] in done else None}
        for s in _schedule(hire, form, done, today or date.today())
    ]
    return out


def for_org(session: Session, org_id: uuid.UUID) -> dict:
    """Assessed readiness next to the check-ins, per hire, for checking whether scores predict outcomes.

    No names or emails: rows are identified by evaluation only. Ordered by start date, never by score.
    """
    rows = session.execute(
        select(m.Hire, m.Evaluation, m.JobRole)
        .join(m.Evaluation, m.Evaluation.id == m.Hire.evaluation_id)
        .join(m.RoleConfigVersion, m.RoleConfigVersion.id == m.Evaluation.role_config_id)
        .join(m.JobRole, m.JobRole.id == m.RoleConfigVersion.job_role_id)
        .where(m.JobRole.org_id == org_id)
        .order_by(m.Hire.started_on, m.Hire.id)
    )
    hires = []
    for hire, ev, role in rows:
        done = _checkins(session, hire)
        hires.append(
            {
                "evaluation_id": ev.id,
                "role": {"id": role.id, "title": role.title},
                "framework": ev.framework_version,
                "started_on": hire.started_on,
                "assessed": _final_levels(session, ev),
                "checkins": {day: _checkin_view(c) for day, c in sorted(done.items())},
            }
        )
    return {
        "note": "Outcome data for checking the assessment, not for judging people. Never sorted by score.",
        "hires": hires,
    }
