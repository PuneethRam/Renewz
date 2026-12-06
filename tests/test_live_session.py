"""The live session (pilot kit v0.6.0 §4–5) on Postgres, with a faked GitHub and the mock LLM.

Rules under test:
- the session can be prepared only after the feedback round (processed, or the window closed);
- preparing locks the written-work Learning proposal and fixes the Step 2 row, never Comment 1's row;
- the sentence read out in Step 2 always comes from the kit's checked list, never the model;
- the notes become LS1-LS4 evidence with the candidate's name removed; a claim the call contradicted
  raises a flag;
- the live levels are drafted from live notes only and locked (changes need a reason) before any
  final readiness decision;
- final = locked live level moved by at most one, and a move needs a cited written item;
- approval waits for the locked live levels.
"""

from __future__ import annotations

import csv
import hashlib
import io

import pytest
from sqlalchemy import select

from renewz_core import DIMENSIONS
from renewz_core import live_session as live
from renewz_core import models as m
from renewz_core.content import attachment_bytes, get_assignment, live_kit_for, load_live_kits
from renewz_core.llm import Gateway, MockProvider
from tests.live_helpers import close_feedback_round, lock_live, notes_body
from tests.test_feedback_round import draft, fdeps, gh, process, proposed, reply_body, rev  # noqa: F401

pytestmark = pytest.mark.db


def decide(client, world, ev, dim, **body):
    return client.post(f"/evaluations/{ev.id}/dimensions/{dim}/decision", headers=rev(world), json=body)


def score(db, ev, dim) -> m.DimensionScore:
    return db.scalar(
        select(m.DimensionScore).where(
            m.DimensionScore.evaluation_id == ev.id, m.DimensionScore.dimension == dim
        )
    )


def ref_of(db, ev, source) -> str:
    return db.scalar(
        select(m.EvidenceItem.ref).where(
            m.EvidenceItem.evaluation_id == ev.id, m.EvidenceItem.source == source
        )
    )


def test_live_session_end_to_end(client, world, db, proposed, fdeps, gh, mock_provider):  # noqa: F811
    token, ev = proposed

    r = client.post(f"/evaluations/{ev.id}/live-session/prepare", headers=rev(world))
    assert r.status_code == 409 and "feedback round first" in r.text

    # Feedback round, with Comment 1 about row 19.
    fb = draft(client, world, ev)
    edits = {
        "comments": [
            {k: c[k] for k in ("kind", "body_md", "expected_note", "cited_refs")} for c in fb["comments"]
        ]
    }
    edits["comments"][0]["body_md"] = (
        "**1. A gap.** Row 19 is a copy of row 6 and is counted twice. Fix the cause."
    )
    assert client.put(f"/evaluations/{ev.id}/feedback", headers=rev(world), json=edits).status_code == 200
    assert client.post(f"/evaluations/{ev.id}/feedback/send", headers=rev(world)).status_code == 200
    view = client.get(f"/c/{token}").json()["feedback"]
    gh.push()
    assert client.post(f"/c/{token}/feedback-reply", json=reply_body(view)).status_code == 200
    r = client.post(f"/evaluations/{ev.id}/live-session/prepare", headers=rev(world))
    assert r.status_code == 409 and "processed" in r.text  # the reply is still being processed
    from renewz_core import feedback

    rnd = feedback.round_for(db, ev)
    assert process(db, rnd.id, fdeps) == "processed"
    learning_w = score(db, ev, "learning")
    w = (learning_w.proposed_status, learning_w.proposed_level, learning_w.proposed_confidence)

    # Prepare: written Learning locks; the Step 2 row is never Comment 1's row.
    wb = client.post(f"/evaluations/{ev.id}/live-session/prepare", headers=rev(world)).json()
    ls = wb["live_session"]
    assert ls["status"] == "prepared"
    assert (
        ls["learning_locked"]["status"],
        ls["learning_locked"]["level"],
        ls["learning_locked"]["confidence"],
    ) == w
    assert ls["step2"]["excluded_rows"] == [6, 19]
    assert (ls["step2"]["row"], ls["step2"]["rule"], ls["step2"]["source"]) == (31, 3, "ai")
    assert ls["step2"]["sentence"] == "Row 31 lists three things in one message, over several lines."
    assert "19" not in ls["row_choices"] and "6" not in ls["row_choices"]
    step2 = next(s for s in ls["script"]["steps"] if s["code"] == "LS2")
    assert step2["read_out"][1].startswith('"Row 31 lists three things')
    call = db.get(m.LlmCall, ls["step2"]["llm_call_id"])
    assert (call.prompt_name, call.prompt_version) == ("live_step2_row", "1.0.0")
    assert client.post(f"/evaluations/{ev.id}/live-session/prepare", headers=rev(world)).status_code == 409
    # The feedback round can't be reopened once written Learning is locked.
    rnd.status = "failed"
    db.flush()
    assert client.post(f"/evaluations/{ev.id}/feedback/retry", headers=rev(world)).status_code == 409
    rnd.status = "processed"
    db.flush()

    # The reviewer can change the row, but not to Comment 1's row or a row without a checked sentence.
    put = f"/evaluations/{ev.id}/live-session/step2"
    assert client.put(put, headers=rev(world), json={"row": 19, "rule": 1, "reason": "x"}).status_code == 422
    assert client.put(put, headers=rev(world), json={"row": 3, "rule": 1, "reason": "x"}).status_code == 422
    assert client.put(put, headers=rev(world), json={"row": 24, "rule": 2, "reason": " "}).status_code == 422
    r = client.put(
        put, headers=rev(world), json={"row": 24, "rule": 2, "reason": "README says it masks PII."}
    )
    assert r.status_code == 200 and r.json()["live_session"]["step2"]["source"] == "reviewer"

    # The next-month file is the kit's, byte for byte.
    r = client.get(f"/evaluations/{ev.id}/live-session/next-month-file", headers=rev(world))
    assert r.status_code == 200 and "trackwise-feedback-next-month.csv" in r.headers["content-disposition"]
    assert hashlib.sha256(r.content).hexdigest().startswith("1efa8b76")
    assert (
        client.get(f"/evaluations/{ev.id}/live-session/next-month-file", headers=h_viewer(world)).status_code
        == 403
    )

    # Deciding readiness before the session is locked is refused.
    r = decide(client, world, ev, "ownership", action="approve")
    assert r.status_code == 422 and "lock its levels" in r.text

    # Notes: names removed, LS1-LS4 evidence, a contradicted written claim is flagged.
    body = notes_body(
        step2={"unverified_claims": "Note says 'counted by hand'; Asha couldn't show any count."},
        step4={"bq_example": "Asha Rao added a CSV check at work; it caught two bad files."},
    )
    r = client.post(f"/evaluations/{ev.id}/live-session/notes", headers=rev(world), json=body)
    assert r.status_code == 200, r.text
    ls = r.json()["live_session"]
    assert ls["status"] == "notes_recorded"
    refs = ls["notes"]["evidence_refs"]
    items = {
        e.features["step"]: e
        for e in db.scalars(
            select(m.EvidenceItem).where(
                m.EvidenceItem.evaluation_id == ev.id, m.EvidenceItem.source == "live_verification"
            )
        )
    }
    assert set(items) == {"LS1", "LS2", "LS3", "LS4"} and {i.ref for i in items.values()} == set(
        refs.values()
    )
    assert "Row 24 contains a phone number" in items["LS2"].excerpt and items["LS2"].features["row"] == 24
    assert items["LS2"].features["dimension_tags"] == ["ownership"]
    everything = " ".join(i.excerpt for i in items.values()) + str(ls["notes"])
    assert "Asha" not in everything and "Rao" not in everything and "[removed]" in everything
    flags = db.scalars(select(m.Flag).where(m.Flag.evaluation_id == ev.id)).all()
    assert any(f.kind == "submission_live_contradiction" and refs["LS2"] in f.detail for f in flags)
    assert (
        client.post(f"/evaluations/{ev.id}/live-session/notes", headers=rev(world), json=body).status_code
        == 409
    )
    assert client.put(put, headers=rev(world), json={"row": 31, "rule": 3, "reason": "x"}).status_code == 409

    # Live levels are drafted from the live notes only: Ownership LS2+LS3, Learning LS3+LS4.
    draft_l = ls["l_draft"]
    assert {c["ref"] for c in draft_l["ownership"]["evidence"]} == {refs["LS2"], refs["LS3"]}
    assert {c["ref"] for c in draft_l["learning"]["evidence"]} == {refs["LS3"], refs["LS4"]}
    assert draft_l["ownership"]["confidence"] != "high"
    prompts = [p for purpose, p in mock_provider.calls if purpose == "live_readiness_score"]
    assert len(prompts) == 2
    for p in prompts:
        sources = {line.split("source=")[1].split()[0] for line in p.splitlines() if line.startswith("[E")}
        assert sources == {"live_verification"}
        assert "Asha" not in p

    # Lock: changing a drafted level needs a reason.
    r = client.post(
        f"/evaluations/{ev.id}/live-session/lock", headers=rev(world), json={"ownership": {"level": 4}}
    )
    assert r.status_code == 422 and "needs a reason" in r.text
    wb = lock_live(
        client, world, ev, ownership={"level": 4, "reason": "LS2 shows an independent hand count."}
    )
    locked = wb["live_session"]["l_locked"]
    assert locked["ownership"]["level"] == 4 and locked["ownership"]["changed_from_draft"]
    assert locked["learning"]["level"] == 3 and not locked["learning"]["changed_from_draft"]
    own = score(db, ev, "ownership")
    assert (own.proposed_level, own.decision) == (4, "pending")
    assert (
        client.post(f"/evaluations/{ev.id}/live-session/lock", headers=rev(world), json={}).status_code == 409
    )

    # Final = L ± 1, and a move needs a cited written item.
    assert decide(client, world, ev, "ownership", action="approve").status_code == 200
    r = decide(client, world, ev, "learning", action="override", level=5, reason="Great replies.")
    assert r.status_code == 422 and "at most 1" in r.text
    r = decide(client, world, ev, "learning", action="override", level=4, reason="Strong replies.")
    assert r.status_code == 422 and "cited written item" in r.text
    ln = ref_of(db, ev, "learning_note")
    r = decide(
        client, world, ev, "learning", action="override", level=4, add_evidence=[ln],
        reason="The learning note's lesson matches what LS3 shows they did.",
    )  # fmt: skip
    assert r.status_code == 200, r.text
    r = decide(client, world, ev, "ownership", action="override", level=2, reason="No.")
    assert r.status_code == 422 and "at most 1" in r.text

    for d in DIMENSIONS:
        assert decide(client, world, ev, d, action="approve").status_code == 200
    assert client.post(f"/evaluations/{ev.id}/approve", headers=rev(world)).status_code == 200
    db.refresh(ev)
    assert ev.status == "approved"


def h_viewer(world):
    from tests.api_helpers import h

    return h(world, "viewer")


def test_no_live_evidence_means_not_scored_and_approval_waits(client, world, db, proposed):  # noqa: F811
    _, ev = proposed
    close_feedback_round(client, world, db, ev)
    r = client.post(f"/evaluations/{ev.id}/live-session/prepare", headers=rev(world))
    assert r.status_code == 200, r.text  # an unanswered round past its deadline doesn't block

    for d in DIMENSIONS:
        decide(client, world, ev, d, action="approve")
    decide(
        client,
        world,
        ev,
        "ownership",
        action="override",
        status="insufficient_evidence",
        reason="No call yet.",
    )
    if score(db, ev, "learning").proposed_status == "scored":
        decide(
            client,
            world,
            ev,
            "learning",
            action="override",
            status="insufficient_evidence",
            reason="No call.",
        )
    else:
        assert decide(client, world, ev, "learning", action="approve").status_code == 200
    r = client.post(f"/evaluations/{ev.id}/approve", headers=rev(world))
    assert r.status_code == 409 and "record the notes and lock" in r.text

    body = notes_body()
    r = client.post(f"/evaluations/{ev.id}/live-session/notes", headers=rev(world), json=body)
    assert r.status_code == 200
    lock_live(
        client, world, ev,
        ownership={"status": "insufficient_evidence", "reason": "Step 2 was cut short; nothing to score."},
    )  # fmt: skip
    r = decide(client, world, ev, "ownership", action="override", status="scored", level=3, reason="x")
    assert r.status_code == 422 and "no live-session evidence" in r.text
    assert decide(client, world, ev, "ownership", action="approve").status_code == 200
    assert decide(client, world, ev, "learning", action="approve").status_code == 200
    assert client.post(f"/evaluations/{ev.id}/approve", headers=rev(world)).status_code == 200


def test_step2_falls_back_to_the_kit_default_when_the_ai_fails(client, world, db, proposed):  # noqa: F811
    _, ev = proposed
    close_feedback_round(client, world, db, ev)
    reviewer = db.scalar(select(m.FeedbackRound.drafted_by).where(m.FeedbackRound.evaluation_id == ev.id))
    ls = live.prepare(db, ev, Gateway([MockProvider(responders={})]), reviewer_id=reviewer)
    assert (ls.step2_row, ls.step2_rule, ls.step2_source, ls.step2_llm_call_id) == (19, 3, "fallback", None)
    assert ls.kit_sha256 == live_kit_for("TWF-2@1.0.0").sha256


def test_notes_need_the_key_observations(client, world, db, proposed):  # noqa: F811
    _, ev = proposed
    close_feedback_round(client, world, db, ev)
    client.post(f"/evaluations/{ev.id}/live-session/prepare", headers=rev(world))
    url = f"/evaluations/{ev.id}/live-session/notes"
    bad = notes_body(step3={"what_broke": "", "other_noticed": "", "enterprise_decision": ""})
    assert client.post(url, headers=rev(world), json=bad).status_code == 422
    bad = notes_body(step3={"ran_on_new_file": "technical_problem"})
    r = client.post(url, headers=rev(world), json=bad)
    assert r.status_code == 422 and "technical problem" in r.text
    ok = notes_body(step3={"ran_on_new_file": "technical_problem"}, technical_problem="Laptop out of memory.")
    r = client.post(url, headers=rev(world), json=ok)
    assert r.status_code == 200
    draft_l = r.json()["live_session"]["l_draft"]
    assert live.TECHNICAL_PROBLEM in draft_l["ownership"]["limitations"]
    assert live.TECHNICAL_PROBLEM in draft_l["learning"]["limitations"]


def test_legacy_framework_has_no_live_session(client, world, db, legacy_framework, fdeps):  # noqa: F811
    from tests.test_pipeline import only_evaluation, run_with, submit_fse1

    submit_fse1(client, world)
    ev = only_evaluation(db)
    assert run_with(db, ev.id, fdeps) == "proposed"
    wb = client.get(f"/review/{ev.id}", headers=rev(world)).json()
    assert wb["live_session"]["available"] is False
    assert client.post(f"/evaluations/{ev.id}/live-session/prepare", headers=rev(world)).status_code == 409


def test_kit_sentences_match_the_data_file():
    """Every sentence read out in Step 2 is true of trackwise-feedback.csv."""
    [kit] = load_live_kits()
    rows = {
        int(r["id"]): r
        for r in csv.DictReader(
            io.StringIO(attachment_bytes(get_assignment("TWF-1", "1.0.0"), "trackwise-feedback.csv").decode())
        )
    }
    assert set(kit.rows) <= set(rows)
    assert rows[9]["feedback"] == rows[1]["feedback"] and rows[19]["feedback"] == rows[6]["feedback"]
    assert rows[10]["feedback"] == "" and rows[28]["feedback"].strip() == "" and rows[28]["feedback"]
    assert (
        rows[17]["plan"] == "Enterprise "
        and rows[7]["plan"] == "enterprise"
        and rows[29]["plan"] == "ENTERPRISE"
    )
    assert rows[46]["plan"] == "pro" and "+44" in rows[24]["feedback"] and "@" in rows[24]["feedback"]
    assert rows[31]["feedback"].count("\n") >= 2 and "/" in rows[34]["submitted_at"]
    assert rows[27]["customer"] == rows[2]["customer"] and "Night mode" in rows[21]["feedback"]
    assert {kit.step(c).segment for c in ("LS1", "LS2", "LS3", "LS4")} == {
        "explain",
        "debug",
        "change",
        "defend",
    }


def test_mentioned_rows():
    assert live.mentioned_rows("Row 19 is a copy of row 6; rows 9 and 10, or 28.") == {6, 9, 10, 19, 28}
    assert live.mentioned_rows("No rows here, 2026-12-06.") == set()
