"""End to end on Postgres: submit → queued evaluation → snapshot → evidence → mock-LLM proposals.

GitHub is faked with an httpx MockTransport serving an internal sample repo; the LLM is
the deterministic mock. Nothing is cloned, installed or executed.
"""

from __future__ import annotations

import contextlib
import json

import httpx
import pytest
from sqlalchemy import func, select

from renewz_core import DIMENSIONS
from renewz_core import models as m
from renewz_core.blobstore import MemoryBlobStore
from renewz_core.llm import Gateway, MockProvider
from renewz_core.llm.factory import MOCK_RESPONDERS
from renewz_core.settings import Settings
from renewz_worker.github import GitHubClient
from renewz_worker.pipeline import PipelineDeps, run
from tests.api_helpers import create_role, h
from tests.sample_repo import COMMITS, FAKE_AWS_KEY, tarball

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("legacy_framework")]

REPO = "https://github.com/asharao/carewell"


def github_transport(*, missing=False):
    api_commits = [
        {
            "sha": c["sha"],
            "commit": {"message": c["message"], "author": {"name": "Asha Rao", "date": c["authored_at"]}},
            "parents": [{}] * c["parents"],
        }
        for c in COMMITS
    ]
    stats = {c["sha"]: c for c in COMMITS}

    def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.path
        if missing:
            return httpx.Response(404)
        if p == "/repos/asharao/carewell":
            return httpx.Response(200, json={"private": False, "default_branch": "main"})
        if p == "/repos/asharao/carewell/commits":
            if req.url.params.get("per_page") == "1":
                return httpx.Response(200, json=api_commits[:1])
            return httpx.Response(200, json=api_commits if req.url.params.get("page") == "1" else [])
        if p.startswith("/repos/asharao/carewell/commits/"):
            c = stats[p.rsplit("/", 1)[1]]
            return httpx.Response(
                200,
                json={"stats": {"additions": c["additions"], "deletions": c["deletions"]}, "files": [{}] * 3},
            )
        if p.startswith("/repos/asharao/carewell/tarball/"):
            return httpx.Response(200, content=tarball())
        return httpx.Response(500)

    return httpx.MockTransport(handler)


@pytest.fixture
def deps():
    return PipelineDeps(
        settings=Settings(env="test"),
        gateway=Gateway([MockProvider(responders=dict(MOCK_RESPONDERS))]),
        blobs=MemoryBlobStore(),
        github=GitHubClient(api_url="https://api.test", transport=github_transport()),
    )


def submit_fse1(client, world) -> tuple[str, dict]:
    role = create_role(client, world, role_key="full_stack_engineer")
    assert client.post(f"/roles/{role['id']}/draft-framework", headers=h(world)).status_code == 200
    r = client.put(
        f"/roles/{role['id']}/assignment", headers=h(world), json={"code": "FSE-1", "version": "1.0.0"}
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/roles/{role['id']}/invitations",
        headers=h(world),
        json={"display_name": "Asha Rao", "email": "asha.rao@example.com"},
    )
    token = r.json()["link"].rsplit("/", 1)[1]
    view = client.get(f"/c/{token}").json()
    client.post(
        f"/c/{token}/consent", json={"purpose": "assessment", "granted": True, "notice_version": "1.0.0"}
    )
    r = client.post(
        f"/c/{token}/submission",
        json={
            "repo_url": REPO,
            "writeup_md": "I am Asha Rao. I prioritised the double-booking guarantee and wrote DECISIONS.md.",
            "followup_answers": {
                f["id"]: "A unique constraint and a row lock in one transaction." for f in view["followups"]
            },
            "confirms_decisions_and_ai_usage": True,
        },
    )
    assert r.status_code == 201, r.text
    return token, role


def only_evaluation(db) -> m.Evaluation:
    return db.scalars(select(m.Evaluation)).one()


def run_with(db, ev_id, deps) -> str:
    return run(lambda: contextlib.nullcontext(db), ev_id, deps)


def test_submission_creates_a_versioned_queued_evaluation_and_enqueues_it(client, world, db, queue):
    submit_fse1(client, world)
    ev = only_evaluation(db)
    assert ev.status == "queued" and queue.enqueued == [ev.id]
    assert (ev.framework_version, ev.assignment_id, ev.assignment_version, ev.rubric_version) == (
        "1.0.0", "FSE-1", "1.0.0", "1.0.0",
    )  # fmt: skip
    assert ev.role_config_version == 1 and ev.pipeline_version


def test_pipeline_produces_cited_proposals_for_all_six_dimensions(client, world, db, deps):
    _, role = submit_fse1(client, world)
    ev = only_evaluation(db)
    assert run_with(db, ev.id, deps) == "proposed"
    db.refresh(ev)

    sub = db.get(m.Submission, ev.submission_id)
    assert sub.repo_commit_sha == "c" * 40  # pinned at submission time
    snap = db.scalars(select(m.RepoSnapshot)).one()
    assert snap.commit_sha == "c" * 40 and snap.file_count == 7 and not snap.truncated
    assert deps.blobs.get(snap.object_key) == tarball()
    assert "Asha" not in json.dumps(snap.commits)

    items = db.scalars(select(m.EvidenceItem).where(m.EvidenceItem.evaluation_id == ev.id)).all()
    assert sorted(int(i.ref[1:]) for i in items) == list(range(1, len(items) + 1))
    blob = json.dumps([[i.pointer, i.excerpt, i.features] for i in items])
    assert "Asha" not in blob and "asharao" not in blob.lower() and "asha.rao@example.com" not in blob
    assert "[CANDIDATE]" in blob
    assert FAKE_AWS_KEY not in blob

    scores = db.scalars(select(m.DimensionScore).where(m.DimensionScore.evaluation_id == ev.id)).all()
    assert sorted(s.dimension for s in scores) == sorted(DIMENSIONS)
    item_ids = {i.id for i in items}
    for s in scores:
        assert s.proposed_confidence != "high" and s.decision == "pending" and s.final_level is None
        call = db.get(m.LlmCall, s.llm_call_id)
        assert (call.model_provider, call.model_id, call.prompt_name, call.prompt_version) == (
            "mock", "mock-1", "dimension_score", "1.0.0",
        )  # fmt: skip
        assert call.evaluation_id == ev.id and deps.blobs.get(call.raw_response_key)
        cites = db.scalars(
            select(m.DimensionEvidence).where(m.DimensionEvidence.dimension_score_id == s.id)
        ).all()
        assert all(c.evidence_item_id in item_ids and c.origin == "llm" for c in cites)
        if s.proposed_status == "scored":
            assert cites
    assert db.scalar(
        select(func.count()).select_from(m.PromptVersion).where(m.PromptVersion.name == "dimension_score")
    )

    assert {"secret_committed", "prompt_injection_detected"} <= set(ev.report_flags)
    assert ev.weighted_index is not None

    # employer-facing view: anonymised, versioned, with the LLM audit trail
    r = client.get(f"/evaluations/{ev.id}", headers=h(world, "reviewer"))
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "proposed" and len(body["dimensions"]) == 6
    assert body["versions"]["assignment"] == "FSE-1@1.0.0" and body["versions"]["rubric"] == "1.0.0"
    assert {c["prompt"] for c in body["llm_calls"]} == {"dimension_score@1.0.0"}
    text = r.text
    assert "Asha" not in text and "asha.rao@example.com" not in text
    assert client.get(f"/evaluations/{ev.id}/evidence", headers=h(world, "reviewer")).status_code == 200
    assert client.get(f"/evaluations/{ev.id}", headers=h(world, "outsider")).status_code == 404

    cands = client.get(f"/roles/{role['id']}/invitations", headers=h(world)).json()
    assert cands[0]["evaluation"]["status"] == "proposed"


def test_rerun_rebuilds_outputs_and_is_admin_only(client, world, db, deps, queue):
    submit_fse1(client, world)
    ev = only_evaluation(db)
    run_with(db, ev.id, deps)
    first = {
        i.ref: i.pointer
        for i in db.scalars(select(m.EvidenceItem).where(m.EvidenceItem.evaluation_id == ev.id))
    }

    assert client.post(f"/evaluations/{ev.id}/rerun", headers=h(world, "reviewer")).status_code == 403
    r = client.post(f"/evaluations/{ev.id}/rerun", headers=h(world))
    assert r.status_code == 202 and r.json()["status"] == "queued" and queue.enqueued[-1] == ev.id
    assert run_with(db, ev.id, deps) == "proposed"
    second = {
        i.ref: i.pointer
        for i in db.scalars(select(m.EvidenceItem).where(m.EvidenceItem.evaluation_id == ev.id))
    }
    assert first == second  # deterministic
    assert db.scalar(select(func.count()).select_from(m.RepoSnapshot)) == 1  # snapshot reused
    assert db.scalar(select(func.count()).select_from(m.DimensionScore)) == 6
    assert (
        db.scalar(select(func.count()).select_from(m.LlmCall).where(m.LlmCall.evaluation_id == ev.id)) == 12
    )  # history kept


def test_a_claimed_evaluation_is_not_run_twice(client, world, db, deps):
    submit_fse1(client, world)
    ev = only_evaluation(db)
    assert run_with(db, ev.id, deps) == "proposed"
    assert run_with(db, ev.id, deps) == "skipped"


def test_withdrawn_candidate_is_not_processed(client, world, db, deps):
    token, _ = submit_fse1(client, world)
    client.post(f"/c/{token}/withdraw")
    ev = only_evaluation(db)
    assert run_with(db, ev.id, deps) == "failed"
    db.refresh(ev)
    assert ev.status_detail == "candidate withdrew; processing stopped"
    assert db.scalar(select(func.count()).select_from(m.RepoSnapshot)) == 0


def test_unreachable_repo_fails_with_a_readable_reason(client, world, db, deps):
    submit_fse1(client, world)
    ev = only_evaluation(db)
    deps.github = GitHubClient(api_url="https://api.test", transport=github_transport(missing=True))
    assert run_with(db, ev.id, deps) == "failed"
    db.refresh(ev)
    assert "not found or not public" in ev.status_detail
    assert db.scalars(select(m.AuditEvent).where(m.AuditEvent.action == "evaluation.failed")).first()


def test_token_budget_exhaustion_leaves_dimensions_for_the_reviewer(client, world, db, deps):
    submit_fse1(client, world)
    ev = only_evaluation(db)
    deps.settings = Settings(env="test", evaluation_max_input_tokens=1)
    assert run_with(db, ev.id, deps) == "proposed"
    scores = db.scalars(select(m.DimensionScore).where(m.DimensionScore.evaluation_id == ev.id)).all()
    unscored = [s for s in scores if s.llm_call_id is None]
    assert len(unscored) == 5 and all(s.proposed_status == "insufficient_evidence" for s in unscored)
    db.refresh(ev)
    assert "incomplete_evidence" in ev.report_flags
