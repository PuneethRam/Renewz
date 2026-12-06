"""Step 4 of the startup-readiness build on Postgres: the candidate's own feedback copy and the
30/60/90-day check-in.

Rules under test:
- a readiness evaluation cannot be released until a reviewer has written the candidate's feedback
  (did well / work on, per readiness dimension); it is editable until release, then locked;
- the candidate's copy shows that feedback, the next level's anchor and their feedback round, and
  never evidence labels, expected-response notes or interviewer notes;
- only a released candidate can be marked as hired, by an employer admin; check-ins open a week
  before each checkpoint, need a concrete example per rating, refuse talk of hours or weekends, are
  append-only, and close after "no longer in the role";
- check-ins are never shown to the candidate or reviewers; the org outcome view has no names.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError

from renewz_core import DIMENSIONS, outcomes
from renewz_core import models as m
from renewz_core.content import load_checkin_forms, load_framework
from renewz_core.errors import Conflict
from tests.api_helpers import h
from tests.live_helpers import (
    FEEDBACK_COPY,
    close_feedback_round,
    lock_live,
    run_live_session,
    write_candidate_feedback,
)
from tests.test_pipeline import deps  # noqa: F401  (fixture)
from tests.test_readiness import proposed  # noqa: F401  (fixture)

pytestmark = pytest.mark.db


def decide(client, world, ev, dim, **body):
    r = client.post(
        f"/evaluations/{ev.id}/dimensions/{dim}/decision", headers=h(world, "reviewer"), json=body
    )
    assert r.status_code == 200, r.text
    return r


def approve_all(client, world, db, ev) -> None:
    close_feedback_round(client, world, db, ev)
    run_live_session(client, world, ev)
    lock_live(client, world, ev)
    for d in ("ownership", "learning", *DIMENSIONS):
        decide(client, world, ev, d, action="approve")
    assert client.post(f"/evaluations/{ev.id}/approve", headers=h(world, "reviewer")).status_code == 200


@pytest.fixture
def released(client, world, db, proposed):  # noqa: F811
    token, _, ev, _ = proposed
    approve_all(client, world, db, ev)
    write_candidate_feedback(client, world, ev)
    assert client.post(f"/evaluations/{ev.id}/release", headers=h(world)).status_code == 200
    db.refresh(ev)
    return token, ev


def test_checkin_form_matches_the_framework():
    (form,) = load_checkin_forms()
    fw = load_framework(form.framework_version)
    assert [q.key for q in form.questions] == [d.key for d in fw.readiness_dimensions]
    assert form.checkpoints == [30, 60, 90]
    assert any("hours" in n for n in form.never_ask) and "weekend" in form.example_banned_terms


def test_feedback_copy_is_written_by_a_reviewer_before_release(client, world, db, proposed):  # noqa: F811
    token, _, ev, _ = proposed
    url = f"/evaluations/{ev.id}/candidate-feedback"
    wb = client.get(f"/review/{ev.id}", headers=h(world, "reviewer")).json()
    assert wb["candidate_feedback"] == {
        "items": None, "updated_at": None, "editable": True, "required_for_release": True,
    }  # fmt: skip

    only_ownership = {"items": {"ownership": FEEDBACK_COPY["items"]["ownership"]}}
    r = client.put(url, headers=h(world, "reviewer"), json=only_ownership)
    assert r.status_code == 422 and "learning" in r.text
    labelled = {
        "items": {**FEEDBACK_COPY["items"], "learning": {"did_well": "See E3.", "work_on": "More tests."}}
    }
    r = client.put(url, headers=h(world, "reviewer"), json=labelled)
    assert r.status_code == 422 and "evidence labels" in r.text
    blank = {"items": {**FEEDBACK_COPY["items"], "learning": {"did_well": "  ", "work_on": "More tests."}}}
    assert client.put(url, headers=h(world, "reviewer"), json=blank).status_code == 422
    assert client.put(url, headers=h(world, "viewer"), json=FEEDBACK_COPY).status_code == 403
    assert client.put(url, headers=h(world, "outsider"), json=FEEDBACK_COPY).status_code == 404

    wb = write_candidate_feedback(client, world, ev)
    assert wb["candidate_feedback"]["items"]["learning"]["work_on"].startswith("When you disagree")
    edited = {
        "items": {**FEEDBACK_COPY["items"], "ownership": {"did_well": "Edited.", "work_on": "Edited too."}}
    }
    wb = write_candidate_feedback(client, world, ev, edited)  # editable before release
    assert wb["candidate_feedback"]["items"]["ownership"]["did_well"] == "Edited."
    actions = db.scalars(select(m.AuditEvent.action).where(m.AuditEvent.entity_id == ev.id)).all()
    assert actions.count("candidate_feedback.saved") == 2

    approve_all(client, world, db, ev)
    write_candidate_feedback(client, world, ev)  # still editable once approved
    assert client.post(f"/evaluations/{ev.id}/release", headers=h(world)).status_code == 200
    r = client.put(url, headers=h(world, "reviewer"), json=FEEDBACK_COPY)
    assert r.status_code == 409 and "before release" in r.text

    mine = client.get(f"/c/{token}/report").json()
    copy = mine["feedback_copy"]
    assert [p["dimension"] for p in copy["readiness"]] == ["ownership", "learning"]
    fw = load_framework(ev.framework_version)
    for p in copy["readiness"]:
        assert p["did_well"] == FEEDBACK_COPY["items"][p["dimension"]]["did_well"]
        level = p["level"]
        if p["status"] == "scored" and level < 5:
            assert p["next_level"] == {
                "level": level + 1,
                "label": fw.scale[level + 1]["label"],
                "looks_like": fw.readiness(p["dimension"]).written_anchors[level + 1],
            }
    assert len(copy["feedback_round"]["comments"]) == 3
    assert all(c["reply_md"] is None for c in copy["feedback_round"]["comments"])  # the window closed
    # Nothing internal: expected-response notes, evidence labels, interviewer notes.
    expected = db.scalars(select(m.FeedbackComment.expected_note)).all()
    assert all(note not in str(copy) for note in expected if note)
    assert "dedupe()" not in str(mine) and "expected_note" not in str(copy)
    assert "feedback_copy" not in client.get(f"/reports/{ev.id}", headers=h(world, "viewer")).json()


def test_checkins_after_the_hire(client, world, db, released):
    token, ev = released
    url = f"/evaluations/{ev.id}"
    started = date.today() - timedelta(days=95)

    view = client.get(f"{url}/outcome", headers=h(world, "viewer")).json()
    assert view["can_mark_hired"] and view["hire"] is None and view["form"]["version"] == "1.0.0"
    assert client.get(f"{url}/outcome", headers=h(world, "reviewer")).status_code == 403
    assert (
        client.get(f"{url}/outcome", headers=h(world, "outsider")).status_code == 404
    )  # other orgs cannot see it exists

    body = {"started_on": started.isoformat()}
    assert client.post(f"{url}/hire", headers=h(world, "viewer"), json=body).status_code == 403
    far = {"started_on": (date.today() + timedelta(days=200)).isoformat()}
    assert client.post(f"{url}/hire", headers=h(world), json=far).status_code == 422
    r = client.post(f"{url}/hire", headers=h(world), json=body)
    assert r.status_code == 201, r.text
    assert client.post(f"{url}/hire", headers=h(world), json=body).status_code == 409
    cps = {c["day"]: c for c in r.json()["checkpoints"]}
    assert [cps[d]["status"] for d in (30, 60, 90)] == ["open", "open", "open"]
    assert (cps[30]["overdue"], cps[60]["overdue"], cps[90]["overdue"]) == (True, True, False)
    assert cps[90]["due_on"] == (started + timedelta(days=90)).isoformat()

    good = {
        "still_in_role": True,
        "ownership": {
            "level": 4,
            "example": "Found the billing double-count before launch and fixed the cause.",
        },
        "learning": {"level": None, "example": ""},  # not seen enough yet
    }
    r = client.post(f"{url}/checkins/30", headers=h(world), json={**good, "learning": None})
    assert r.status_code == 422 and "not seen enough yet" in r.text
    no_example = {**good, "ownership": {"level": 4, "example": "Good."}}
    r = client.post(f"{url}/checkins/30", headers=h(world), json=no_example)
    assert r.status_code == 422 and "concrete example" in r.text
    hours = {**good, "ownership": {"level": 5, "example": "Stayed late and worked every weekend to ship it."}}
    r = client.post(f"{url}/checkins/30", headers=h(world), json=hours)
    assert r.status_code == 422 and "not hours" in r.text
    assert client.post(f"{url}/checkins/45", headers=h(world), json=good).status_code == 404
    assert client.post(f"{url}/checkins/30", headers=h(world, "viewer"), json=good).status_code == 403

    r = client.post(f"{url}/checkins/30", headers=h(world), json=good)
    assert r.status_code == 201, r.text
    day30 = next(c for c in r.json()["checkpoints"] if c["day"] == 30)
    assert day30["status"] == "recorded" and day30["checkin"]["ownership"]["level"] == 4
    assert client.post(f"{url}/checkins/30", headers=h(world), json=good).status_code == 409
    with pytest.raises(DBAPIError, match="append-only"), db.begin_nested():
        db.execute(update(m.OutcomeCheckin).values(ownership_level=5))

    left = {"still_in_role": False, "ownership": {"level": 3, "example": "Shipped the export feature well."}}
    assert client.post(f"{url}/checkins/60", headers=h(world), json=left).status_code == 422
    r = client.post(f"{url}/checkins/60", headers=h(world), json={"still_in_role": False})
    assert r.status_code == 201, r.text
    r = client.post(f"{url}/checkins/90", headers=h(world), json=good)
    assert r.status_code == 409 and "closed" in r.text
    statuses = [c["status"] for c in client.get(f"{url}/outcome", headers=h(world)).json()["checkpoints"]]
    assert statuses == ["recorded", "recorded", "closed"]

    org = client.get(f"/orgs/{world.org.id}/outcomes", headers=h(world)).json()
    (hire,) = org["hires"]
    assert set(hire["assessed"]) == {"ownership", "learning"}
    assert hire["checkins"]["30"]["ownership"]["level"] == 4 and not hire["checkins"]["60"]["still_in_role"]
    assert "Asha" not in str(org) and "asha.rao@example.com" not in str(org)
    assert client.get(f"/orgs/{world.org.id}/outcomes", headers=h(world, "viewer")).status_code == 403

    # The candidate never sees the check-ins; the released report does not change.
    mine = client.get(f"/c/{token}/report").json()
    assert "billing double-count" not in str(mine) and "checkin" not in str(mine).lower()
    rep = client.get(f"/reports/{ev.id}", headers=h(world)).json()
    assert "billing double-count" not in str(rep)


def test_checkins_open_a_week_before_they_are_due(db, released):
    _, ev = released
    actor = db.scalar(select(m.AppUser.id))
    start = date(2027, 1, 4)
    outcomes.mark_hired(db, ev, outcomes.HireInput(started_on=start), actor_id=actor, today=start)
    view = outcomes.view(db, ev, today=start + timedelta(days=22))
    assert [c["status"] for c in view["checkpoints"]] == ["upcoming", "upcoming", "upcoming"]
    body = outcomes.CheckinInput(still_in_role=False)
    with pytest.raises(Conflict, match="opens on 2027-01-27"):
        outcomes.record_checkin(db, ev, 30, body, actor_id=actor, today=start + timedelta(days=22))
    view = outcomes.view(db, ev, today=start + timedelta(days=23))
    assert view["checkpoints"][0]["status"] == "open"


def test_hire_needs_a_released_report(client, world, db, proposed):  # noqa: F811
    _, _, ev, _ = proposed
    r = client.post(
        f"/evaluations/{ev.id}/hire", headers=h(world), json={"started_on": date.today().isoformat()}
    )
    assert r.status_code == 409 and "released" in r.text
