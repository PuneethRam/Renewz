"""Every mutating route writes an `audit_event` (architecture §8). Rows are append-only."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from renewz_core import models as m


def record(
    session: Session,
    *,
    action: str,
    entity: str,
    entity_id: uuid.UUID | None,
    org_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
    actor_kind: str = "user",
    data: dict[str, Any] | None = None,
) -> None:
    session.add(
        m.AuditEvent(
            org_id=org_id,
            actor_id=actor_id,
            actor_kind=actor_kind,
            action=action,
            entity=entity,
            entity_id=entity_id,
            data=data or {},
        )
    )
