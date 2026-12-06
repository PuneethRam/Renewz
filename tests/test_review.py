"""Week 5 on Postgres: human review → approval → release → report, compare and candidate view.

Builds on the pipeline fixtures: an FSE-1 submission scored by the mock LLM.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from renewz_core import DIMENSIONS
from renewz_core import models as m
from tests.api_helpers import h
from tests.test_pipeline import deps, only_evaluation, run_with, submit_fse1  # noqa: F401  (deps is a fixture)

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("legacy_framework")]


@pytest.fixture
def proposed(client, world, db, deps):  # noqa: F811
    token, role = submit_fse1(client, world)
    ev = only_evaluation(db)
    assert run_with(db, ev.id, deps) == "proposed"
    return token, role, ev


def bench(client, world, ev, who="reviewer") -> dict:
    r = client.get(f"/review/{ev.id}", headers=h(world, who))
    assert r.status_code == 200, r.text
    return r.json()


def decide(client, world, ev, dim, who="reviewer", **body):
    return client.post(f"/evaluations/{ev.id}/dimensions/{dim}/decision", headers=h(world, who), json=body)


def approve_all(client, world, ev, skip=()):
    for d in DIMENSIONS:
        if d not in skip:
            r = decide(client, world, ev, d, action="approve")
            assert r.status_code == 200, r.text


def scored_dimension(view) -> dict:
    return next(d for d in view["dimensions"] if d["proposed_status"] == "scored")


def test_review_approve_release_report(client, world, db, proposed):
    token, role, ev = proposed

    view = bench(client, world, ev)
    assert view["identity"] is None and "Asha" not in str(view)  # anonymised until approval
    assert set(view["verification_guide"]) == {"explain", "change", "debug", "defend"}
    queue = client.get(f"/review/queue?org_id={world.org.id}", headers=h(world, "reviewer")).json()
    assert [q["evaluation_id"] for q in queue] == [str(ev.id)] and "Asha" not in str(queue)

    target = scored_dimension(view)
    dim = target["dimension"]
    new_level = 4 if target["proposed_level"] != 4 else 3
    approve_all(client, world, ev, skip=(dim,))
    db.refresh(ev)
    assert ev.status == "in_review"

    r = client.post(f"/evaluations/{ev.id}/approve", headers=h(world, "reviewer"))
    assert r.status_code == 409 and dim in r.json()["detail"]

    r = decide(
        client, world, ev, dim, action="override", level=new_level, reason="Live answer showed more depth."
    )
    assert r.status_code == 200, r.text
    after = next(d for d in r.json()["dimensions"] if d["dimension"] == dim)
    assert (after["decision"], after["final_level"]) == ("overridden", new_level)
    [o] = r.json()["overrides"]
    assert (o["dimension"], o["field"], o["from"], o["to"]) == (
        dim, "level", str(target["proposed_level"]), str(new_level),
    )  # fmt: skip
    assert o["reason"] == "Live answer showed more depth."

    r = client.post(f"/evaluations/{ev.id}/approve", headers=h(world, "reviewer"))
    assert r.status_code == 200, r.text
    approved = r.json()
    assert approved["status"] == "approved"
    assert approved["identity"]["name"] == "Asha Rao"  # revealed only once scoring is locked
    db.refresh(ev)
    assert ev.weighted_index is not None

    # locked: no more decisions, no rerun; only an admin may release
    assert decide(client, world, ev, dim, action="approve").status_code == 409
    assert client.post(f"/evaluations/{ev.id}/rerun", headers=h(world)).status_code == 409
    assert client.get(f"/reports/{ev.id}", headers=h(world, "viewer")).status_code == 403
    assert client.post(f"/evaluations/{ev.id}/release", headers=h(world, "reviewer")).status_code == 403
    assert client.get(f"/c/{token}/report").status_code == 404

    r = client.post(f"/evaluations/{ev.id}/release", headers=h(world))
    assert r.status_code == 200 and r.json()["status"] == "released"

    rep = client.get(f"/reports/{ev.id}", headers=h(world, "viewer")).json()
    assert rep["candidate"]["name"] == "Asha Rao" and rep["index"] is not None
    assert [p["dimension"] for p in rep["profile"]] == list(DIMENSIONS)
    by_dim = {p["dimension"]: p for p in rep["profile"]}
    assert by_dim[dim]["level"] == new_level and by_dim[dim]["review_reasons"] == [
        "Live answer showed more depth."
    ]
    assert rep["versions"]["rubric"] == "1.0.0" and rep["versions"]["models"]
    assert len(rep["verify_live"]) == 6  # nothing is high confidence without live notes
    assert rep["limitations"] and "not run" in rep["limitations"][0]
    assert client.get(f"/reports/{ev.id}", headers=h(world, "outsider")).status_code == 404

    mine = client.get(f"/c/{token}/report")
    assert mine.status_code == 200
    assert "flags" not in mine.json() and "overrides" not in mine.json() and "candidate" not in mine.json()
    assert client.get(f"/c/{token}").json()["report_released"] is True

    actions = set(db.scalars(select(m.AuditEvent.action).where(m.AuditEvent.org_id == world.org.id)))
    assert {
        "review.started",
        "review.dimension_approved",
        "review.dimension_overridden",
        "review.approved",
        "report.released",
        "report.viewed",
    } <= actions


def test_override_rules(client, world, db, proposed):
    _, _, ev = proposed
    dim = scored_dimension(bench(client, world, ev))["dimension"]

    assert decide(client, world, ev, dim, action="override", level=5).status_code == 422  # no reason
    assert decide(client, world, ev, dim, action="override", reason="same").status_code == 422  # no change
    assert decide(client, world, ev, dim, action="approve", level=5).status_code == 422
    assert (
        decide(client, world, ev, dim, action="override", add_evidence=["E999"], reason="x").status_code
        == 422
    )
    assert decide(client, world, ev, "dimension_7", action="approve").status_code == 404
    assert decide(client, world, ev, dim, who="viewer", action="approve").status_code == 403
    assert decide(client, world, ev, dim, who="outsider", action="approve").status_code == 404

    # `high` needs 3+ cited items from 2+ source types including tests or live verification
    one = scored_dimension(bench(client, world, ev))["evidence"][1:]
    r = decide(
        client,
        world,
        ev,
        dim,
        action="override",
        confidence="high",
        remove_evidence=[c["ref"] for c in one],
        reason="Feels strong.",
    )
    assert r.status_code == 422 and "high confidence" in r.text

    # an overridden dimension cannot silently go back to the proposal
    assert (
        decide(client, world, ev, dim, action="override", level=1, reason="Too generous.").status_code == 200
    )
    assert decide(client, world, ev, dim, action="approve").status_code == 409

    # overrides are append-only in the database
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("UPDATE review_override SET reason = 'edited'"))


def test_live_note_enables_high_confidence_and_can_flag_contradictions(client, world, db, proposed):
    _, _, ev = proposed
    dim = "technical_judgment"
    r = client.post(
        f"/evaluations/{ev.id}/live-notes",
        headers=h(world, "reviewer"),
        json={
            "segment": "explain",
            "question": "Where is the double-booking guarantee enforced?",
            "answer_summary": "Unique constraint on (doctor, slot) plus a row lock; showed the migration.",
            "dimension_tags": [dim],
            "observed_level": 4,
            "contradicts_submission": True,
            "contradiction_detail": "Said tests cover concurrency; the test file does not.",
        },
    )
    assert r.status_code == 201, r.text
    live_ref = r.json()["evidence_ref"]

    view = bench(client, world, ev)
    assert view["live_notes"][0]["evidence_ref"] == live_ref
    assert "submission_live_contradiction" in {f["kind"] for f in view["flags"]}
    items = {e["ref"]: e for e in view["evidence_items"]}
    assert items[live_ref]["source"] == "live_verification"

    others = [e["ref"] for e in view["evidence_items"] if e["source"] in ("code", "tests")][:2]
    r = decide(
        client,
        world,
        ev,
        dim,
        action="override",
        status="scored",
        level=4,
        confidence="high",
        add_evidence=[live_ref, *others],
        reason="Live explanation confirmed the locking design.",
    )
    assert r.status_code == 200, r.text
    after = next(d for d in r.json()["dimensions"] if d["dimension"] == dim)
    assert after["final_confidence"] == "high"
    assert live_ref in {c["ref"] for c in after["evidence"] if c["origin"] == "reviewer"}
    fields = {o["field"] for o in r.json()["overrides"]}
    assert {"confidence", "evidence_added"} <= fields

    assert (
        client.post(
            f"/evaluations/{ev.id}/live-notes",
            headers=h(world, "reviewer"),
            json={
                "segment": "explain",
                "question": "q",
                "answer_summary": "a",
                "contradicts_submission": True,
            },
        ).status_code
        == 422
    )  # a contradiction needs a description

    # The candidate's report says a live note was cited but never shows what it says.
    approve_all(client, world, ev, skip=(dim,))
    assert client.post(f"/evaluations/{ev.id}/approve", headers=h(world, "reviewer")).status_code == 200
    assert client.post(f"/evaluations/{ev.id}/release", headers=h(world)).status_code == 200
    token = proposed[0]
    mine = {p["dimension"]: p for p in client.get(f"/c/{token}/report").json()["profile"]}[dim]
    [live] = [e for e in mine["evidence"] if e["source"] == "live_verification"]
    assert live["ref"] == live_ref and live["excerpt"] is None and live["note"] is None
    assert "row lock" not in str(mine)
    assert mine["review_reasons"] == ["Live explanation confirmed the locking design."]  # one per override
    employer = client.get(f"/reports/{ev.id}", headers=h(world)).json()
    emp = {p["dimension"]: p for p in employer["profile"]}[dim]
    assert "row lock" in next(e["excerpt"] for e in emp["evidence"] if e["ref"] == live_ref)


def test_withdrawn_candidate_cannot_be_reviewed(client, world, db, proposed):
    token, _, ev = proposed
    assert client.post(f"/c/{token}/withdraw").status_code == 200
    r = decide(client, world, ev, DIMENSIONS[0], action="approve")
    assert r.status_code == 409
    assert client.get(f"/review/queue?org_id={world.org.id}", headers=h(world, "reviewer")).json() == []


def test_compare_keeps_requested_order_and_needs_released_reports(client, world, db, deps):  # noqa: F811
    token, role = submit_fse1(client, world)
    first = only_evaluation(db)
    run_with(db, first.id, deps)
    # a second candidate on the same role
    r = client.post(
        f"/roles/{role['id']}/invitations",
        headers=h(world),
        json={"display_name": "Ravi Kumar", "email": "ravi@example.com"},
    )
    tok2 = r.json()["link"].rsplit("/", 1)[1]
    view = client.get(f"/c/{tok2}").json()
    client.post(
        f"/c/{tok2}/consent", json={"purpose": "assessment", "granted": True, "notice_version": "1.0.0"}
    )
    assert (
        client.post(
            f"/c/{tok2}/submission",
            json={
                "repo_url": "https://github.com/asharao/carewell",
                "writeup_md": "I focused on the booking flow and documented trade-offs in DECISIONS.md.",
                "followup_answers": {f["id"]: "Constraint plus transaction." for f in view["followups"]},
                "confirms_decisions_and_ai_usage": True,
            },
        ).status_code
        == 201
    )
    second = db.scalars(select(m.Evaluation).where(m.Evaluation.id != first.id)).one()
    # both submissions share one test transaction (same now()); give them distinct times
    db.get(m.Submission, first.submission_id).submitted_at -= timedelta(minutes=5)
    run_with(db, second.id, deps)

    ids = f"{second.id},{first.id}"
    assert (
        client.get(f"/roles/{role['id']}/compare?evaluation_ids={ids}", headers=h(world)).status_code == 409
    )

    for ev in (first, second):
        approve_all(client, world, ev)
        assert client.post(f"/evaluations/{ev.id}/approve", headers=h(world, "reviewer")).status_code == 200
        assert client.post(f"/evaluations/{ev.id}/release", headers=h(world)).status_code == 200

    released = client.get(f"/roles/{role['id']}/released", headers=h(world, "viewer")).json()
    assert [r["evaluation_id"] for r in released] == [str(first.id), str(second.id)]  # submission order

    r = client.get(f"/roles/{role['id']}/compare?evaluation_ids={ids}", headers=h(world, "viewer"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert [c["evaluation_id"] for c in body["columns"]] == [str(second.id), str(first.id)]  # as requested
    assert [c["candidate"]["name"] for c in body["columns"]] == ["Ravi Kumar", "Asha Rao"]
    assert set(body["columns"][0]["dimensions"]) == set(DIMENSIONS)

    bad = f"{first.id},{first.id}"
    assert (
        client.get(f"/roles/{role['id']}/compare?evaluation_ids={bad}", headers=h(world)).status_code == 422
    )
    assert client.get(f"/roles/{role['id']}/compare?evaluation_ids=nope", headers=h(world)).status_code == 422
    assert (
        client.get(
            f"/roles/{role['id']}/compare?evaluation_ids={ids}", headers=h(world, "outsider")
        ).status_code
        == 404
    )
