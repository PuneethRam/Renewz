"""Prompt registration is idempotent, safe under concurrent workers, and refuses edited templates."""

from __future__ import annotations

import threading
import uuid

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from renewz_core import models as m
from renewz_core.llm import PromptRef
from renewz_core.prompts import PublishedPromptChanged, ensure_prompt_version

pytestmark = pytest.mark.db


def test_registration_is_idempotent_and_rejects_changed_templates(db):
    ref = PromptRef(name=f"t-{uuid.uuid4().hex[:8]}", version="1.0.0", template="Score $x")
    ensure_prompt_version(db, ref, {})
    ensure_prompt_version(db, ref, {})
    with pytest.raises(PublishedPromptChanged):
        ensure_prompt_version(db, PromptRef(ref.name, ref.version, "Score $x differently"), {})


def test_two_workers_registering_the_same_prompt_do_not_collide(db_engine):
    """Regression: the second of two concurrent evaluations failed with a unique violation."""
    ref = PromptRef(name=f"race-{uuid.uuid4().hex[:8]}", version="1.0.0", template="Score $x")
    errors: list[BaseException] = []
    try:
        with Session(db_engine) as a:
            ensure_prompt_version(a, ref, {})  # inserted, not yet committed

            def second_worker():
                try:
                    with Session(db_engine) as b:
                        ensure_prompt_version(b, ref, {})  # waits for `a`, then sees its row
                        b.commit()
                except BaseException as e:  # noqa: BLE001
                    errors.append(e)

            t = threading.Thread(target=second_worker)
            t.start()
            t.join(timeout=0.5)
            assert t.is_alive()  # blocked on a's uncommitted row
            a.commit()
            t.join(timeout=10)
        assert not errors, errors
    finally:
        with Session(db_engine) as s:
            s.execute(delete(m.PromptVersion).where(m.PromptVersion.name == ref.name))
            s.commit()
