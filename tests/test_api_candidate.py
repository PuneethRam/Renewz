"""Candidate portal: consent before data, valid submission, withdrawal at any stage, expiry."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from renewz_core import models as m
from tests.api_helpers import invite, ready_role

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("legacy_framework")]

WRITEUP = "I scoped the MVP to the core flow, wrote DECISIONS.md and logged AI use in AI_USAGE.md."


def _answers(view: dict) -> dict[str, str]:
    return {f["id"]: f"Answer to {f['text'][:20]}" for f in view["followups"]}


def _consent(client, token, **kw):
    return client.post(
        f"/c/{token}/consent",
        json={"purpose": "assessment", "granted": True, "notice_version": "1.0.0", **kw},
    )


def _submit(client, token, view, **kw):
    body = {
        "repo_url": "https://github.com/asha-dev/ai-triage.git",
        "writeup_md": WRITEUP,
        "followup_answers": _answers(view),
        "confirms_decisions_and_ai_usage": True,
        **kw,
    }
    return client.post(f"/c/{token}/submission", json=body)


def test_portal_flow(client, world, db):
    token = invite(client, world, ready_role(client, world))

    view = client.get(f"/c/{token}").json()
    assert view["status"] == "invited" and view["employer"] == "Acme"
    assert "There is no automatic rejection" in view["notice"]["body_md"]
    assert view["assignment"]["code"].startswith("APE") and view["assignment"]["brief_md"]
    assert len(view["followups"]) >= 1
    assert not {"score", "weights", "candidate_email", "rubric"} & set(view)

    assert _submit(client, token, view).status_code == 409  # no consent yet
    assert _consent(client, token, notice_version="0.9.0").status_code == 409
    assert _consent(client, token, granted=False).status_code == 422
    r = _consent(client, token)
    assert r.status_code == 200 and r.json()["status"] == "started"
    assert r.json()["consents"] == {"assessment": True}

    assert _submit(client, token, view, repo_url="https://gitlab.com/a/b").status_code == 422
    assert _submit(client, token, view, followup_answers={}).status_code == 422
    assert _submit(client, token, view, writeup_md="too short").status_code == 422
    assert _submit(client, token, view, confirms_decisions_and_ai_usage=False).status_code == 422

    r = _submit(client, token, view)
    assert r.status_code == 201, r.text
    assert r.json()["repo_url"] == "https://github.com/asha-dev/ai-triage"
    assert _submit(client, token, view).status_code == 409  # one submission per invitation

    r = client.post(f"/c/{token}/withdraw")
    assert r.json()["status"] == "withdrawn"
    assert client.post(f"/c/{token}/withdraw").json()["status"] == "withdrawn"  # idempotent
    consents = [
        (c.purpose, c.granted)
        for c in db.scalars(select(m.ConsentRecord).order_by(m.ConsentRecord.created_at))
    ]
    assert consents == [("assessment", True), ("assessment", False)]
    actions = set(db.scalars(select(m.AuditEvent.action).where(m.AuditEvent.actor_kind == "candidate")))
    assert actions == {"consent.recorded", "submission.created", "invitation.withdrawn"}


def test_optional_retention_consent(client, world):
    token = invite(client, world, ready_role(client, world))
    _consent(client, token)
    r = _consent(client, token, purpose="retention", granted=False)
    assert r.json()["consents"] == {"assessment": True, "retention": False}
    bad = client.post(
        f"/c/{token}/consent", json={"purpose": "fairness_selfid", "granted": True, "notice_version": "1.0.0"}
    )
    assert bad.status_code == 422  # not offered until counsel reviews the consent text


def test_expired_invitation(client, world, db):
    token = invite(client, world, ready_role(client, world))
    inv = db.scalar(select(m.Invitation))
    inv.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    assert client.get(f"/c/{token}").json()["status"] == "expired"
    assert _consent(client, token).status_code == 410


def test_unknown_token(client):
    assert client.get("/c/not-a-real-token").status_code == 404
    assert client.post("/c/not-a-real-token/withdraw").status_code == 404
