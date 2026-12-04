"""Employer flow: create role from JD → draft framework → edit → pick assignment → invite."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from renewz_api.deps import ANY_MEMBER, EMPLOYER, EMPLOYER_ADMIN, Config, Db, Llm, User, require_member
from renewz_core import models as m
from renewz_core import roles as svc
from renewz_core.content import RoleKey

router = APIRouter(tags=["roles"])


class RoleIn(BaseModel):
    org_id: uuid.UUID
    title: str = Field(min_length=1, max_length=200)
    role_key: RoleKey
    jd_text: str = Field(min_length=50, max_length=30_000)


class AssignmentChoiceIn(BaseModel):
    code: str
    version: str
    followup_ordinals: list[int] | None = None


class InvitationIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    email: EmailStr


def _role(db, user, role_id: uuid.UUID, roles: tuple[str, ...]) -> m.JobRole:
    role = svc.get_role(db, role_id)
    require_member(db, user, role.org_id, roles)
    return role


def _role_out(role: m.JobRole) -> dict:
    return {
        "id": role.id,
        "org_id": role.org_id,
        "title": role.title,
        "role_key": role.role_key,
        "jd_text": role.jd_text,
        "created_at": role.created_at,
    }


def _config_out(db, cfg: m.RoleConfigVersion | None) -> dict | None:
    if cfg is None:
        return None
    ra = svc.role_assignment_for(db, cfg)
    assignment = None
    if ra is not None:
        av = db.get(m.AssignmentVersion, ra.assignment_version_id)
        rv = db.get(m.RubricVersion, ra.rubric_version_id)
        ordinals = db.scalars(
            select(m.FollowupQuestion.ordinal).where(m.FollowupQuestion.id.in_(ra.followup_ids))
        ).all()
        assignment = {
            "code": av.assignment.code,
            "version": av.version,
            "rubric_version": rv.version,
            "title": av.assignment.title,
            "followup_ordinals": sorted(ordinals),
            "rationale": ra.selection_rationale,
        }
    llm = db.get(m.LlmCall, cfg.draft_llm_call_id) if cfg.draft_llm_call_id else None
    return {
        "id": cfg.id,
        "version": cfg.version,
        "status": cfg.status,
        "locked_at": cfg.locked_at,
        "framework_version": db.get(m.FrameworkVersion, cfg.framework_version_id).version,
        "weights": cfg.weights,
        "subfocus": cfg.subfocus,
        "responsibility_map": cfg.responsibility_map,
        "assignment": assignment,
        "draft_source": (
            {
                "provider": llm.model_provider,
                "model": llm.model_id,
                "prompt": f"{llm.prompt_name}@{llm.prompt_version}",
            }
            if llm
            else None
        ),
    }


@router.post("/roles", status_code=201)
def create_role(body: RoleIn, db: Db, user: User) -> dict:
    require_member(db, user, body.org_id, EMPLOYER_ADMIN)
    role = svc.create_role(
        db,
        org_id=body.org_id,
        title=body.title,
        role_key=body.role_key,
        jd_text=body.jd_text,
        actor_id=user.id,
    )
    db.commit()
    return _role_out(role)


@router.get("/roles")
def list_roles(db: Db, user: User, org_id: Annotated[uuid.UUID, Query()]) -> list[dict]:
    require_member(db, user, org_id, ANY_MEMBER)
    roles = db.scalars(
        select(m.JobRole).where(m.JobRole.org_id == org_id).order_by(m.JobRole.created_at.desc())
    )
    return [_role_out(r) for r in roles]


@router.get("/roles/{role_id}")
def get_role(role_id: uuid.UUID, db: Db, user: User) -> dict:
    role = _role(db, user, role_id, ANY_MEMBER)
    return {**_role_out(role), "config": _config_out(db, svc.latest_config(db, role))}


@router.post("/roles/{role_id}/draft-framework")
def draft_framework(role_id: uuid.UUID, db: Db, user: User, gateway: Llm) -> dict:
    role = _role(db, user, role_id, EMPLOYER_ADMIN)
    cfg, rationale = svc.draft_framework(db, role, gateway, actor_id=user.id)
    db.commit()
    return {"config": _config_out(db, cfg), "rationale": rationale, "llm_failed": rationale is None}


@router.put("/roles/{role_id}/config")
def update_config(role_id: uuid.UUID, body: svc.RoleConfigInput, db: Db, user: User) -> dict:
    role = _role(db, user, role_id, EMPLOYER_ADMIN)
    cfg = svc.update_config(db, role, body, actor_id=user.id)
    db.commit()
    return _config_out(db, cfg)


@router.get("/roles/{role_id}/assignment-options")
def assignment_options(role_id: uuid.UUID, db: Db, user: User) -> list[dict]:
    role = _role(db, user, role_id, ANY_MEMBER)
    return svc.assignment_options(db, role)


@router.put("/roles/{role_id}/assignment")
def select_assignment(role_id: uuid.UUID, body: AssignmentChoiceIn, db: Db, user: User) -> dict:
    role = _role(db, user, role_id, EMPLOYER_ADMIN)
    svc.select_assignment(
        db,
        role,
        code=body.code,
        version=body.version,
        followup_ordinals=body.followup_ordinals,
        actor_id=user.id,
    )
    db.commit()
    return _config_out(db, svc.latest_config(db, role))


@router.post("/roles/{role_id}/invitations", status_code=201)
def invite(role_id: uuid.UUID, body: InvitationIn, db: Db, user: User, settings: Config) -> dict:
    """Locks the configuration on first invite. The link is shown once; only its hash is stored."""
    role = _role(db, user, role_id, EMPLOYER_ADMIN)
    inv, token = svc.invite(
        db, role, display_name=body.display_name, email=body.email, settings=settings, actor_id=user.id
    )
    db.commit()
    return {
        "id": inv.id,
        "status": inv.status,
        "expires_at": inv.expires_at,
        "link": f"{settings.web_base_url.rstrip('/')}/c/{token}",
    }


@router.get("/roles/{role_id}/invitations")
def list_invitations(role_id: uuid.UUID, db: Db, user: User) -> list[dict]:
    role = _role(db, user, role_id, EMPLOYER)
    return svc.list_invitations(db, role)
