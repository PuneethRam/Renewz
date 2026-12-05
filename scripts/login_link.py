"""Print a short-lived sign-in link for an employer admin or reviewer. Any environment.

Staging has no email delivery yet, so an operator with shell access to the API service
runs this instead (for example `railway ssh --service api`). It creates the org, user and
membership if they are missing, so it also bootstraps a fresh deployment. Idempotent.

python scripts/login_link.py --email founder@renewz.ai --role employer_admin --org "Renewz Demo"

The token travels in the URL fragment, so it never reaches a server log. It expires after
RENEWZ_LOGIN_TOKEN_TTL_S (15 minutes by default).
"""

from __future__ import annotations

import argparse

from sqlalchemy import select

from renewz_core import auth
from renewz_core import models as m
from renewz_core.db import session_factory
from renewz_core.settings import get_settings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", required=True)
    parser.add_argument("--role", choices=["employer_admin", "reviewer"], default="employer_admin")
    parser.add_argument("--org", default="Renewz Demo")
    args = parser.parse_args()
    settings = get_settings()
    email = args.email.lower()
    with session_factory()() as s, s.begin():
        org = s.scalar(select(m.Org).where(m.Org.name == args.org))
        if org is None:
            org = m.Org(name=args.org)
            s.add(org)
            s.flush()
        user = s.scalar(select(m.AppUser).where(m.AppUser.email == email))
        if user is None:
            user = m.AppUser(email=email, name=email.split("@")[0])
            s.add(user)
            s.flush()
        membership = s.scalar(
            select(m.OrgMembership).where(
                m.OrgMembership.org_id == org.id, m.OrgMembership.user_id == user.id
            )
        )
        if membership is None:
            s.add(m.OrgMembership(org_id=org.id, user_id=user.id, role=args.role))
            role = args.role
        else:
            role = membership.role
        user_id = str(user.id)
    token = auth.issue(settings, "login", user_id)
    print(f"{role} {email} in {args.org}")
    print(f"{settings.web_base_url.rstrip('/')}/login#token={token}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
