"""Helpers to take an evaluation through the feedback round and the live session over the API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from renewz_core import feedback
from renewz_core import models as m
from tests.api_helpers import h


def close_feedback_round(client, world, db, ev) -> None:
    """Draft and send the comments 49 hours ago, so the reply window is closed with no reply."""
    r = client.post(f"/evaluations/{ev.id}/feedback/draft", headers=h(world, "reviewer"))
    assert r.status_code == 200, r.text
    reviewer = db.scalar(select(m.FeedbackRound.drafted_by).where(m.FeedbackRound.evaluation_id == ev.id))
    feedback.send(db, ev, reviewer_id=reviewer, now=datetime.now(UTC) - timedelta(hours=49))
    db.flush()


def notes_body(**overrides) -> dict:
    body = {
        "step1": {
            "user_named": "Head of product, for monthly planning.",
            "top_asks": "Export, dark mode, SSO.",
            "northwind_mentioned": "yes",
        },
        "step2": {
            "shown": "Opened dedupe() in clean.py, filtered the CSV: export is 7 customers, by hand.",
            "where_looked": "data, then code",
            "found_in_code": "yes",
            "unverified_claims": "",
        },
        "step3": {
            "ran_on_new_file": "yes",
            "what_broke": "KeyError on plan; noticed it and added a column mapping with a header check.",
            "other_noticed": "Row 8 duplicates row 2; lower-case enterprise in row 3.",
            "enterprise_decision": "Enterprise first, by theme with counts; the logo ask costs a slot.",
            "checked_after": "yes",
            "ai_use": "Asked the assistant for the mapping, read it, then re-ran and compared counts.",
            "tell_head_of_product": "Northwind's renewal is in three weeks; SSO needs a date.",
        },
        "step4": {
            "differently": "Check the header and value distribution of any new file before trusting counts.",
            "bq_example": "Added a CSV check to our ingest job after a miscount; it caught two bad files.",
        },
        "timing": "",
        "technical_problem": "",
    }
    for key, value in overrides.items():
        body[key] = {**body[key], **value} if isinstance(value, dict) else value
    return body


def run_live_session(client, world, ev, **notes) -> dict:
    """Prepare, record notes. Returns the workbench (live levels drafted, not locked)."""
    r = client.post(f"/evaluations/{ev.id}/live-session/prepare", headers=h(world, "reviewer"))
    assert r.status_code == 200, r.text
    r = client.post(
        f"/evaluations/{ev.id}/live-session/notes", headers=h(world, "reviewer"), json=notes_body(**notes)
    )
    assert r.status_code == 200, r.text
    return r.json()


FEEDBACK_COPY = {
    "items": {
        "ownership": {
            "did_well": "You ranked by distinct customers and said why, then checked export by hand.",
            "work_on": "Say who the tool is for before you build, so every cut follows from it.",
        },
        "learning": {
            "did_well": "You fixed plan names at the cause and re-ran the counts on the new file.",
            "work_on": "When you disagree with a review comment, show the data that convinced you.",
        },
    }
}


def write_candidate_feedback(client, world, ev, body: dict | None = None) -> dict:
    r = client.put(
        f"/evaluations/{ev.id}/candidate-feedback", headers=h(world, "reviewer"), json=body or FEEDBACK_COPY
    )
    assert r.status_code == 200, r.text
    return r.json()


def lock_live(client, world, ev, **changes) -> dict:
    r = client.post(f"/evaluations/{ev.id}/live-session/lock", headers=h(world, "reviewer"), json=changes)
    assert r.status_code == 200, r.text
    return r.json()
