"""Employer flow over the API: JD → draft → edit → assignment → invite (lock rule)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from renewz_core import auth
from renewz_core import models as m
from renewz_core.content import load_framework
from renewz_core.llm.factory import mock_role_config_draft
from tests.api_helpers import create_role, h, invite, ready_role

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("legacy_framework")]
APE_DEFAULTS = load_framework("1.0.0").roles["ai_product_engineer"].default_weights


def test_jd_to_invite_happy_path(client, world, db):
    role = create_role(client, world)
    rid = role["id"]

    r = client.post(f"/roles/{rid}/draft-framework", headers=h(world))
    assert r.status_code == 200, r.text
    body = r.json()
    cfg = body["config"]
    assert body["llm_failed"] is False
    assert cfg["version"] == 1 and cfg["status"] == "draft"
    assert cfg["weights"] == APE_DEFAULTS
    assert len(cfg["responsibility_map"]) == 4
    assert cfg["draft_source"] == {"provider": "mock", "model": "mock-1", "prompt": "role_config_draft@1.0.0"}
    assert db.scalar(select(m.PromptVersion).where(m.PromptVersion.name == "role_config_draft")) is not None

    edited = {**APE_DEFAULTS, "ai_leverage": 25, "communication": 5}
    edited["execution"] = 100 - sum(v for k, v in edited.items() if k != "execution")
    r = client.put(
        f"/roles/{rid}/config",
        headers=h(world),
        json={
            "weights": edited,
            "subfocus": {"ai_leverage": ["evals before shipping prompts"]},
            "responsibility_map": cfg["responsibility_map"],
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["weights"] == edited and r.json()["version"] == 1

    opts = client.get(f"/roles/{rid}/assignment-options", headers=h(world)).json()
    assert [o["code"][:3] for o in opts] == ["APE"] * 3
    assert [o["recommended"] for o in opts] == [True, False, False]
    assert all("rubric" in o and len(o["followups"]) >= 3 for o in opts)

    pick = opts[1]
    r = client.put(
        f"/roles/{rid}/assignment",
        headers=h(world),
        json={"code": pick["code"], "version": pick["version"]},
    )
    assert r.status_code == 200, r.text
    asg = r.json()["assignment"]
    assert asg["code"] == pick["code"]
    assert asg["followup_ordinals"] == list(range(1, pick["followups_to_ask"] + 1))

    token = invite(client, world, role)
    inv = db.scalar(select(m.Invitation))
    assert inv.token_hash == auth.hash_invite_token(token) and token not in inv.token_hash
    cfg1 = db.scalar(select(m.RoleConfigVersion).where(m.RoleConfigVersion.version == 1))
    assert cfg1.status == "locked" and cfg1.locked_at is not None

    # Lock rule: editing after the first invite creates version 2, carrying the assignment over.
    r = client.put(f"/roles/{rid}/config", headers=h(world), json={"weights": APE_DEFAULTS})
    assert r.status_code == 200
    assert r.json()["version"] == 2 and r.json()["status"] == "draft"
    assert r.json()["assignment"]["code"] == pick["code"]
    db.refresh(cfg1)
    assert cfg1.weights == edited

    rows = client.get(f"/roles/{rid}/invitations", headers=h(world)).json()
    assert [(x["status"], x["config_version"]) for x in rows] == [("invited", 1)]

    actions = set(db.scalars(select(m.AuditEvent.action)))
    assert {
        "role.created",
        "role_config.drafted",
        "role_config.updated",
        "role_assignment.selected",
        "role_config.locked",
        "invitation.created",
    } <= actions


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"weights": {**APE_DEFAULTS, "communication": 3}}, "outside 5-35"),
        ({"weights": {**APE_DEFAULTS, "communication": 15}}, "must be 100"),
        ({"weights": {k: v for k, v in APE_DEFAULTS.items() if k != "execution"}}, "missing dimensions"),
        ({"weights": APE_DEFAULTS, "subfocus": {"execution": ["a", "b", "c", "d"]}}, "at most 3"),
    ],
)
def test_config_validation(client, world, change, message):
    role = create_role(client, world)
    r = client.put(f"/roles/{role['id']}/config", headers=h(world), json=change)
    assert r.status_code == 422
    assert message in str(r.json()["detail"])


def test_assignment_must_match_role_and_followup_count(client, world):
    role = create_role(client, world)
    client.post(f"/roles/{role['id']}/draft-framework", headers=h(world))
    r = client.put(
        f"/roles/{role['id']}/assignment", headers=h(world), json={"code": "FSE-1", "version": "1.0.0"}
    )
    assert r.status_code == 422
    r = client.put(
        f"/roles/{role['id']}/assignment",
        headers=h(world),
        json={"code": "APE-1", "version": "1.0.0", "followup_ordinals": [1]},
    )
    assert r.status_code == 422


def test_invite_requires_assignment(client, world):
    role = create_role(client, world)
    client.post(f"/roles/{role['id']}/draft-framework", headers=h(world))
    r = client.post(
        f"/roles/{role['id']}/invitations",
        headers=h(world),
        json={"display_name": "A", "email": "a@example.com"},
    )
    assert r.status_code == 409


def test_permissions(client, world):
    role = create_role(client, world)
    rid = role["id"]
    assert client.get(f"/roles/{rid}").status_code == 401
    assert client.get(f"/roles/{rid}", headers={"Authorization": "Bearer junk"}).status_code == 401
    assert client.get(f"/roles/{rid}", headers=h(world, "outsider")).status_code == 404
    assert client.get(f"/roles/{rid}", headers=h(world, "viewer")).status_code == 200
    assert client.post(f"/roles/{rid}/draft-framework", headers=h(world, "viewer")).status_code == 403
    assert client.get(f"/roles/{rid}/invitations", headers=h(world, "viewer")).status_code == 200
    # Reviewers stay blind to candidate identity, so they cannot list invitations.
    assert client.get(f"/roles/{rid}/invitations", headers=h(world, "reviewer")).status_code == 403
    r = client.post(
        "/roles",
        headers=h(world, "outsider"),
        json={
            "org_id": str(world.org.id),
            "title": "x",
            "role_key": "full_stack_engineer",
            "jd_text": "x" * 60,
        },
    )
    assert r.status_code == 404


def test_draft_repairs_invalid_llm_output(client, world, db, mock_provider):
    role = create_role(client, world)
    replies = iter([lambda *_: {"responsibilities": [], "weights": {}}, mock_role_config_draft])
    mock_provider.responders["role_config_draft"] = lambda *a: next(replies)(*a)
    r = client.post(f"/roles/{role['id']}/draft-framework", headers=h(world))
    assert r.json()["llm_failed"] is False
    statuses = list(db.scalars(select(m.LlmCall.status).order_by(m.LlmCall.created_at)))
    assert statuses == ["invalid_output", "ok"]


def test_draft_falls_back_to_defaults_when_llm_fails(client, world, db, mock_provider):
    role = create_role(client, world)
    mock_provider.responders["role_config_draft"] = lambda *_: {"weights": {"execution": 100}}
    r = client.post(f"/roles/{role['id']}/draft-framework", headers=h(world))
    assert r.status_code == 200
    assert r.json()["llm_failed"] is True
    assert r.json()["config"]["weights"] == APE_DEFAULTS
    calls = list(db.scalars(select(m.LlmCall)))
    assert [c.status for c in calls] == ["invalid_output", "invalid_output"]
    assert all(c.prompt_version == "1.0.0" and c.model_provider == "mock" for c in calls)


def test_magic_link_sign_in(client, world, db):
    admin = db.scalar(select(m.AppUser).where(m.AppUser.name == "admin"))
    r = client.post("/auth/magic-link", json={"email": admin.email})
    assert r.status_code == 202
    session = client.post("/auth/session", json={"token": r.json()["dev_login_token"]}).json()[
        "session_token"
    ]
    me = client.get("/me", headers={"Authorization": f"Bearer {session}"}).json()
    assert me["email"] == admin.email and me["orgs"][0]["role"] == "employer_admin"
    unknown = client.post("/auth/magic-link", json={"email": "nobody@example.com"})
    assert unknown.status_code == 202 and "dev_login_token" not in unknown.json()
    # A login token is not a session token, and vice versa.
    assert client.post("/auth/session", json={"token": session}).status_code == 401


def test_ready_role_helper(client, world):
    role = ready_role(client, world)
    assert client.get(f"/roles/{role['id']}", headers=h(world)).json()["config"]["assignment"] is not None
