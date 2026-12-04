"""Create a local org, an employer admin and a reviewer. Local/test only; idempotent.

.venv/bin/python scripts/seed_dev.py --org "Renewz Demo" --admin admin@example.com
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import select

from renewz_core import models as m
from renewz_core.content_sync import sync_content
from renewz_core.db import session_factory
from renewz_core.settings import get_settings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", default="Renewz Demo")
    parser.add_argument("--admin", default="admin@example.com")
    parser.add_argument("--reviewer", default="reviewer@example.com")
    args = parser.parse_args()
    if not get_settings().is_dev:
        print("seed_dev is for local/test environments only", file=sys.stderr)
        return 1
    with session_factory()() as s:
        sync_content(s)
        org = s.scalar(select(m.Org).where(m.Org.name == args.org)) or m.Org(name=args.org)
        s.add(org)
        s.flush()
        for email, role in ((args.admin, "employer_admin"), (args.reviewer, "reviewer")):
            email = email.lower()
            user = s.scalar(select(m.AppUser).where(m.AppUser.email == email))
            if user is None:
                user = m.AppUser(email=email, name=email.split("@")[0])
                s.add(user)
                s.flush()
            if (
                s.scalar(
                    select(m.OrgMembership).where(
                        m.OrgMembership.org_id == org.id, m.OrgMembership.user_id == user.id
                    )
                )
                is None
            ):
                s.add(m.OrgMembership(org_id=org.id, user_id=user.id, role=role))
            print(f"{role}: {email}")
        s.commit()
        print(f"org: {org.name} ({org.id})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
