from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def db_engine():
    """A migrated PostgreSQL database. Skips unless RENEWZ_TEST_DATABASE_URL is set.

    The database is reset to an empty public schema, so never point this at real data.
    """
    url = os.environ.get("RENEWZ_TEST_DATABASE_URL")
    if not url:
        pytest.skip("RENEWZ_TEST_DATABASE_URL not set")
    from alembic import command
    from alembic.config import Config

    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    yield engine
    engine.dispose()


@pytest.fixture
def db(db_engine):
    """A session inside a transaction that is rolled back after each test."""
    with db_engine.connect() as conn:
        trans = conn.begin()
        session = Session(bind=conn, join_transaction_mode="create_savepoint")
        yield session
        session.close()
        trans.rollback()


@pytest.fixture
def legacy_framework(monkeypatch):
    """New role configurations use framework 1.0.0 (six technical dimensions, FSE/APE library).

    Evaluations created on 1.0.0 must keep working after 2.0.0 became current.
    """
    from renewz_core import roles

    monkeypatch.setattr(roles, "CURRENT_FRAMEWORK", "1.0.0")


from tests.api_helpers import client, mock_provider, queue, world  # noqa: E402, F401  (shared API fixtures)
