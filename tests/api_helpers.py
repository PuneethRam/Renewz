"""Shared API test fixtures: a seeded org, users in each role, a TestClient on the test DB."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from renewz_api import deps
from renewz_api.main import app
from renewz_core import auth
from renewz_core import models as m
from renewz_core.content_sync import sync_content
from renewz_core.llm import Gateway, MockProvider
from renewz_core.llm.factory import MOCK_RESPONDERS
from renewz_core.settings import Settings, get_settings

JD = """AI-native Product Engineer, seed-stage B2B SaaS.

- Ship customer-facing features end to end, from design to production.
- Build LLM-powered workflows with evals and prompt versioning.
- Talk to users and turn feedback into product decisions.
- Write clear design docs and review teammates' code.
"""


@dataclass
class World:
    org: m.Org
    other_org: m.Org
    tokens: dict[str, str]
    settings: Settings


def make_world(db) -> World:
    sync_content(db)
    settings = Settings(env="test", web_base_url="http://web.test")
    org, other = m.Org(name="Acme"), m.Org(name="Other")
    db.add_all([org, other])
    db.flush()
    tokens = {}
    for name, org_, role in (
        ("admin", org, "employer_admin"),
        ("viewer", org, "employer_viewer"),
        ("reviewer", org, "reviewer"),
        ("outsider", other, "employer_admin"),
    ):
        user = m.AppUser(email=f"{name}-{uuid.uuid4().hex[:6]}@example.com", name=name)
        db.add(user)
        db.flush()
        db.add(m.OrgMembership(org_id=org_.id, user_id=user.id, role=role))
        tokens[name] = auth.issue(settings, "session", str(user.id))
    db.flush()
    return World(org=org, other_org=other, tokens=tokens, settings=settings)


@pytest.fixture
def world(db) -> World:
    return make_world(db)


@pytest.fixture
def mock_provider() -> MockProvider:
    return MockProvider(responders=dict(MOCK_RESPONDERS))


class FakeQueue:
    """Records enqueued evaluations and feedback rounds instead of talking to Redis."""

    def __init__(self) -> None:
        self.enqueued: list[uuid.UUID] = []
        self.feedback_rounds: list[uuid.UUID] = []

    def evaluation(self, evaluation_id: uuid.UUID) -> bool:
        self.enqueued.append(evaluation_id)
        return True

    def feedback(self, round_id: uuid.UUID) -> bool:
        self.feedback_rounds.append(round_id)
        return True


@pytest.fixture
def queue() -> FakeQueue:
    return FakeQueue()


@pytest.fixture
def client(db, world, mock_provider, queue):
    app.dependency_overrides[deps.get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: world.settings
    app.dependency_overrides[deps.get_gateway] = lambda: Gateway(providers=[mock_provider])
    app.dependency_overrides[deps.get_enqueuer] = lambda: queue
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def h(world: World, who: str = "admin") -> dict[str, str]:
    return {"Authorization": f"Bearer {world.tokens[who]}"}


def create_role(client, world, role_key="ai_product_engineer") -> dict:
    r = client.post(
        "/roles",
        headers=h(world),
        json={"org_id": str(world.org.id), "title": "AI PE", "role_key": role_key, "jd_text": JD},
    )
    assert r.status_code == 201, r.text
    return r.json()


def ready_role(client, world) -> dict:
    """A role with a drafted config and the recommended assignment selected."""
    role = create_role(client, world)
    assert client.post(f"/roles/{role['id']}/draft-framework", headers=h(world)).status_code == 200
    best = client.get(f"/roles/{role['id']}/assignment-options", headers=h(world)).json()[0]
    r = client.put(
        f"/roles/{role['id']}/assignment",
        headers=h(world),
        json={"code": best["code"], "version": best["version"]},
    )
    assert r.status_code == 200, r.text
    return role


def invite(client, world, role) -> str:
    r = client.post(
        f"/roles/{role['id']}/invitations",
        headers=h(world),
        json={"display_name": "Asha", "email": "asha@example.com"},
    )
    assert r.status_code == 201, r.text
    return r.json()["link"].rsplit("/", 1)[1]
