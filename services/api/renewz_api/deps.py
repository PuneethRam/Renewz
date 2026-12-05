"""Request dependencies: database session, settings, LLM gateway, job queue, authentication, membership."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from renewz_core import auth
from renewz_core import models as m
from renewz_core.db import session_factory
from renewz_core.llm import Gateway
from renewz_core.llm.factory import build_gateway
from renewz_core.queue import ArqEnqueuer, Enqueuer
from renewz_core.settings import Settings, get_settings

EMPLOYER_ADMIN = ("employer_admin",)
EMPLOYER = ("employer_admin", "employer_viewer")
ANY_MEMBER = ("employer_admin", "employer_viewer", "reviewer")


def get_db() -> Iterator[Session]:
    """Routes commit explicitly after a successful mutation; anything else is rolled back."""
    with session_factory()() as session:
        yield session


def get_gateway(settings: Annotated[Settings, Depends(get_settings)]) -> Gateway:
    return build_gateway(settings)


def get_enqueuer(settings: Annotated[Settings, Depends(get_settings)]) -> Enqueuer:
    return ArqEnqueuer(settings)


Db = Annotated[Session, Depends(get_db)]
Config = Annotated[Settings, Depends(get_settings)]
Llm = Annotated[Gateway, Depends(get_gateway)]
Queue = Annotated[Enqueuer, Depends(get_enqueuer)]


def current_user(
    db: Db, settings: Config, authorization: Annotated[str | None, Header()] = None
) -> m.AppUser:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "sign in required")
    try:
        subject = auth.verify(settings, "session", authorization.removeprefix("Bearer ").strip())
        user = db.get(m.AppUser, uuid.UUID(subject))
    except (auth.InvalidToken, ValueError):
        user = None
    if user is None:
        raise HTTPException(401, "invalid or expired session")
    return user


User = Annotated[m.AppUser, Depends(current_user)]


def require_member(db: Session, user: m.AppUser, org_id: uuid.UUID, roles: tuple[str, ...]) -> None:
    role = db.scalar(
        select(m.OrgMembership.role).where(
            m.OrgMembership.org_id == org_id, m.OrgMembership.user_id == user.id
        )
    )
    if role is None:
        # Do not reveal whether another org's resource exists.
        raise HTTPException(404, "not found")
    if role not in roles:
        raise HTTPException(403, "your role cannot do this")
