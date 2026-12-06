"""Framework 2.0.0 on Postgres: startup-readiness scores (ownership, learning) next to the technical six.

Rules under test (founder decision 2026-12-05, pilot kit v0.6.0):
- the AI proposes written-work levels only, from the dimension's written sources, never `high`;
- commit history and time logs are never shown to readiness scoring (no hours, no timestamps);
- a readiness score can be approved as scored only with a cited live-session note, from the
  structured live session (ad-hoc notes are refused for framework 2.0.0);
- readiness is never weighted and never changes the index;
- reports show readiness first.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from renewz_core import DIMENSIONS, READINESS_DIMENSIONS, SCORED_DIMENSIONS
from renewz_core import models as m
from renewz_core.content import load_framework
from renewz_core.rules import FinalScore, weighted_index
from tests.api_helpers import create_role, h
from tests.live_helpers import close_feedback_round, lock_live, run_live_session, write_candidate_feedback
from tests.test_pipeline import REPO, deps, only_evaluation, run_with  # noqa: F401  (deps is a fixture)

pytestmark = pytest.mark.db

DECISIONS = {
    "What I assumed, and what I'd have asked": "The user is the head of product. I'd ask how they plan.",
    "What I cut, and why": "No login: a local first version. Listed under risks.",
    "Risks, and what I'd check before shipping": "Duplicates inflate counts; I counted export rows by hand.",
    "What I'd do next": "Re-run monthly and flag time-sensitive renewals.",
}


def submit_trackwise(client, world) -> tuple[str, dict]:
    role = create_role(client, world, role_key="full_stack_engineer")
    assert client.post(f"/roles/{role['id']}/draft-framework", headers=h(world)).status_code == 200
    options = client.get(f"/roles/{role['id']}/assignment-options", headers=h(world)).json()
    assert [o["code"] for o in options] == ["TWF-2"]  # the 2.0.0 library for this role
    r = client.put(
        f"/roles/{role['id']}/assignment", headers=h(world), json={"code": "TWF-2", "version": "1.0.0"}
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
            "writeup_md": "How I used AI: drafted the parser, then checked counts by hand. Time: 40 min.",
            "followup_answers": {f["id"]: DECISIONS[f["text"]] for f in view["followups"]},
            "confirms_decisions_and_ai_usage": True,
        },
    )
    assert r.status_code == 201, r.text
    return token, role


@pytest.fixture
def proposed(client, world, db, deps):  # noqa: F811
    token, role = submit_trackwise(client, world)
    ev = only_evaluation(db)
    assert run_with(db, ev.id, deps) == "proposed"
    db.refresh(ev)
    return token, role, ev, deps


def decide(client, world, ev, dim, **body):
    return client.post(
        f"/evaluations/{ev.id}/dimensions/{dim}/decision", headers=h(world, "reviewer"), json=body
    )


def test_pipeline_proposes_written_readiness_levels_without_timing_evidence(client, world, db, proposed):
    _, _, ev, pipeline_deps = proposed
    assert (ev.framework_version, ev.assignment_id) == ("2.0.0", "TWF-2")
    scores = {
        s.dimension: s
        for s in db.scalars(select(m.DimensionScore).where(m.DimensionScore.evaluation_id == ev.id))
    }
    assert set(scores) == set(SCORED_DIMENSIONS)

    own = scores["ownership"]
    assert own.proposed_status == "scored" and own.proposed_confidence != "high"
    assert "live-session evidence" in own.limitations
    call = db.get(m.LlmCall, own.llm_call_id)
    assert (call.prompt_name, call.prompt_version) == ("readiness_score", "1.0.0")

    # No feedback round yet: learning has no written evidence, so there is no call and no guess.
    learn = scores["learning"]
    assert (learn.proposed_status, learn.proposed_level, learn.llm_call_id) == (
        "insufficient_evidence",
        None,
        None,
    )

    [mock] = pipeline_deps.gateway.providers
    readiness_prompts = [p for purpose, p in mock.calls if purpose == "readiness_score"]
    assert len(readiness_prompts) == 1
    assert "source=commit_history" not in readiness_prompts[0]
    assert "source=time_log" not in readiness_prompts[0]
    assert "source=followup_answers" in readiness_prompts[0]

    # The provisional index is the technical index; readiness levels play no part in it.
    cfg = db.get(m.RoleConfigVersion, ev.role_config_id)
    technical = [
        FinalScore(d, scores[d].proposed_status, scores[d].proposed_level, scores[d].proposed_confidence)
        for d in DIMENSIONS
    ]
    assert (
        ev.weighted_index == weighted_index(technical, cfg.weights, load_framework("2.0.0").confidence).index
    )

    view = client.get(f"/evaluations/{ev.id}", headers=h(world, "reviewer")).json()
    assert [d["dimension"] for d in view["dimensions"]] == list(SCORED_DIMENSIONS)
    assert [d["group"] for d in view["dimensions"][:2]] == ["readiness", "readiness"]


def test_weighted_index_ignores_readiness_scores():
    rules = load_framework("2.0.0").confidence
    weights = load_framework("2.0.0").roles["full_stack_engineer"].default_weights
    technical = [FinalScore(d, "scored", 3, "medium") for d in DIMENSIONS]
    with_readiness = technical + [FinalScore(d, "scored", 5, "medium") for d in READINESS_DIMENSIONS]
    assert weighted_index(with_readiness, weights, rules).index == Decimal("3.0")
    assert not weighted_index(with_readiness, weights, rules).renormalised


def test_readiness_needs_a_cited_live_note_and_reports_come_first(client, world, db, proposed):
    token, role, ev, _ = proposed

    # Approving the written-work proposal as a final score is refused.
    r = decide(client, world, ev, "ownership", action="approve")
    assert r.status_code == 422 and "live-session note" in r.text
    # So is a reviewer override without live evidence.
    r = decide(client, world, ev, "ownership", action="override", level=4, reason="Strong decisions note.")
    assert r.status_code == 422

    # Ad-hoc live notes are refused: live evidence comes from the structured session.
    r = client.post(
        f"/evaluations/{ev.id}/live-notes",
        headers=h(world, "reviewer"),
        json={"segment": "debug", "question": "q", "answer_summary": "a", "dimension_tags": ["ownership"]},
    )
    assert r.status_code == 409 and "structured live session" in r.text

    close_feedback_round(client, world, db, ev)
    wb = run_live_session(client, world, ev)
    ls3, ls4 = (wb["live_session"]["notes"]["evidence_refs"][c] for c in ("LS3", "LS4"))
    lock_live(client, world, ev)
    dn = db.scalar(
        select(m.EvidenceItem.ref).where(
            m.EvidenceItem.evaluation_id == ev.id, m.EvidenceItem.source == "decision_notes"
        )
    )

    r = decide(
        client, world, ev, "ownership", action="override", level=4, add_evidence=[dn],
        reason="LS2 independent hand count, and the decisions note's ranking choice she explained in LS2.",
    )  # fmt: skip
    assert r.status_code == 200, r.text
    r = decide(client, world, ev, "learning", action="approve")
    assert r.status_code == 200, r.text
    learning = next(d for d in r.json()["dimensions"] if d["dimension"] == "learning")
    assert {e["ref"] for e in learning["evidence"]} == {ls3, ls4}  # the locked live level and its notes

    # Every dimension, readiness included, must be decided before approval.
    r = client.post(f"/evaluations/{ev.id}/approve", headers=h(world, "reviewer"))
    assert r.status_code == 409 and "problem_solving" in r.json()["detail"]
    for d in DIMENSIONS:
        assert decide(client, world, ev, d, action="approve").status_code == 200
    index_before = db.scalar(select(m.Evaluation.weighted_index).where(m.Evaluation.id == ev.id))
    assert client.post(f"/evaluations/{ev.id}/approve", headers=h(world, "reviewer")).status_code == 200
    db.refresh(ev)
    assert ev.weighted_index == index_before  # readiness levels did not move the index
    r = client.post(f"/evaluations/{ev.id}/release", headers=h(world))
    assert r.status_code == 409 and "candidate's feedback" in r.text
    write_candidate_feedback(client, world, ev)
    assert client.post(f"/evaluations/{ev.id}/release", headers=h(world)).status_code == 200

    rep = client.get(f"/reports/{ev.id}", headers=h(world, "viewer")).json()
    assert [p["dimension"] for p in rep["readiness"]] == ["ownership", "learning"]
    assert [p["dimension"] for p in rep["profile"]] == list(DIMENSIONS)
    assert all("weight" not in p for p in rep["readiness"])
    assert rep["readiness"][0]["level"] == 4 and "Ownership" in rep["strengths"]
    assert "Not weighted" in rep["readiness_note"] and "hours" in rep["readiness_note"]

    mine = client.get(f"/c/{token}/report").json()
    own = mine["readiness"][0]
    assert all(e["excerpt"] is None for e in own["evidence"] if e["source"] == "live_verification")
    assert "dedupe()" not in str(mine["readiness"])
