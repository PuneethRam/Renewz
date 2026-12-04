"""Employer and reviewer sign-in. Candidates never sign in; they use their invitation link."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, EmailStr
from sqlalchemy import select

from renewz_api.deps import Config, Db, User
from renewz_core import auth
from renewz_core import models as m

router = APIRouter(tags=["auth"])


class MagicLinkIn(BaseModel):
    email: EmailStr


class SessionIn(BaseModel):
    token: str


@router.post("/auth/magic-link", status_code=202)
def request_magic_link(body: MagicLinkIn, db: Db, settings: Config) -> dict:
    """Always answers the same way, so it does not reveal which emails have accounts.

    Email delivery is chosen at hosting time. Until then the login token is returned
    directly in local/test only, and nowhere else.
    """
    user = db.scalar(select(m.AppUser).where(m.AppUser.email == body.email.lower()))
    out: dict = {"sent": True}
    if settings.is_dev and user is not None:
        out["dev_login_token"] = auth.issue(settings, "login", str(user.id))
    return out


@router.post("/auth/session")
def create_session(body: SessionIn, db: Db, settings: Config) -> dict:
    try:
        user_id = auth.verify(settings, "login", body.token)
    except auth.InvalidToken:
        raise HTTPException(401, "invalid or expired sign-in link") from None
    if db.get(m.AppUser, user_id) is None:
        raise HTTPException(401, "invalid or expired sign-in link")
    return {"session_token": auth.issue(settings, "session", user_id), "expires_in": settings.session_ttl_s}


@router.get("/me")
def me(user: User, db: Db) -> dict:
    rows = db.execute(
        select(m.Org, m.OrgMembership.role)
        .join(m.OrgMembership, m.OrgMembership.org_id == m.Org.id)
        .where(m.OrgMembership.user_id == user.id)
        .order_by(m.Org.name)
    ).all()
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "orgs": [{"id": org.id, "name": org.name, "role": role} for org, role in rows],
    }
