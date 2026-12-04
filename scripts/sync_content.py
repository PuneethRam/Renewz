#!/usr/bin/env python3
"""Sync content/ into the database. Run after migrations on every deploy."""

from __future__ import annotations

from renewz_core.content_sync import sync_content
from renewz_core.db import session_factory


def main() -> None:
    with session_factory()() as session, session.begin():
        report = sync_content(session)
    print(f"created: {', '.join(report.created) or '-'}")
    print(f"unchanged: {', '.join(report.unchanged) or '-'}")


if __name__ == "__main__":
    main()
