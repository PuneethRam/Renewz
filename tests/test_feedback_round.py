"""The feedback round (pilot kit v0.6.0 §3) on Postgres, with a faked GitHub and the mock LLM.

Rules under test:
- the first AI draft locks the written-work Ownership proposal before any comment exists;
- the reviewer edits and sends; template placeholders, uncited R1/R2 and missing expected notes block sending;
- candidates see the comments but never the expected notes or evidence refs;
- the reply window is 48 hours; replies need all three comments and the three-line learning note;
- the Part 2 commit is pinned and diffed statically; Learning is re-proposed from the replies, the
  learning note and the diff only (no commit history, time log or reply time);
- approval waits while a reply is open or being processed.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from renewz_core import feedback
from renewz_core import models as m
from renewz_core.blobstore import MemoryBlobStore
from renewz_core.llm import Gateway, MockProvider
from renewz_core.llm.factory import MOCK_RESPONDERS
from renewz_core.settings import Settings
from renewz_worker import feedback_round
from renewz_worker.feedback_round import Tree, diff_trees
from renewz_worker.github import GitHubClient
from renewz_worker.pipeline import PipelineDeps
from tests.api_helpers import h
from tests.sample_repo import COMMITS, FILES, tarball
from tests.test_pipeline import only_evaluation, run_with
from tests.test_readiness import submit_trackwise

PART1_SHA, PART2_SHA = COMMITS[0]["sha"], "d" * 40
PART2_FILES = {
    **FILES,
    "src/booking.py": FILES["src/booking.py"].replace(
        "def book(conn, doctor_id, slot_start, patient):",
        "def normalise(value):\n    return value.strip().lower()\n\n\n"
        "def book(conn, doctor_id, slot_start, patient):",
    ),
    "tests/test_normalise.py": "from src.booking import normalise\n\n\ndef test_normalise():\n"
    "    assert normalise(' Enterprise ') == 'enterprise'\n",
}


class FakeGitHub:
    """Serves Part 1 until `push()`, then a Part 2 head on top of it (or a rewritten history)."""

    def __init__(self) -> None:
        self.head, self.files, self.keeps_part1 = PART1_SHA, FILES, True

    def push(self, *, rewritten: bool = False) -> None:
        self.head, self.files, self.keeps_part1 = PART2_SHA, PART2_FILES, not rewritten

    def transport(self) -> httpx.MockTransport:
        def commit(sha: str, msg: str) -> dict:
            return {
                "sha": sha,
                "commit": {"message": msg, "author": {"date": "2026-12-02T10:00:00Z"}},
                "parents": [{}],
            }

        def handler(req: httpx.Request) -> httpx.Response:
            p = req.url.path
            if p == "/repos/asharao/carewell":
                return httpx.Response(200, json={"private": False, "default_branch": "main"})
            if p == "/repos/asharao/carewell/commits":
                history = [commit(self.head, "Normalise plan names")] if self.head == PART2_SHA else []
                if self.keeps_part1:
                    history += [commit(c["sha"], c["message"]) for c in COMMITS]
                if req.url.params.get("per_page") == "1":
                    return httpx.Response(200, json=history[:1])
                return httpx.Response(200, json=history if req.url.params.get("page") == "1" else [])
            if p.startswith("/repos/asharao/carewell/commits/"):
                return httpx.Response(200, json={"stats": {"additions": 1, "deletions": 0}, "files": [{}]})
            if p.startswith("/repos/asharao/carewell/tarball/"):
                return httpx.Response(200, content=tarball(self.files))
            return httpx.Response(500)

        return httpx.MockTransport(handler)


@pytest.fixture
def gh() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def fdeps(gh) -> PipelineDeps:
    return PipelineDeps(
        settings=Settings(env="test"),
        gateway=Gateway([MockProvider(responders=dict(MOCK_RESPONDERS))]),
        blobs=MemoryBlobStore(),
        github=GitHubClient(api_url="https://api.test", transport=gh.transport()),
    )


@pytest.fixture
def proposed(client, world, db, fdeps):
    token, _ = submit_trackwise(client, world)
    ev = only_evaluation(db)
    assert run_with(db, ev.id, fdeps) == "proposed"
    db.refresh(ev)
    return token, ev


def rev(world):
    return h(world, "reviewer")


def draft(client, world, ev) -> dict:
    r = client.post(f"/evaluations/{ev.id}/feedback/draft", headers=rev(world))
    assert r.status_code == 200, r.text
    return r.json()["feedback"]


def reply_body(view: dict, **note) -> dict:
    return {
        "replies": {
            c["id"]: f"Reply to {c['kind']}: fixed at the cause and re-ran it." for c in view["comments"]
        },
        "learning_note": {
            "changed": "Added a normalise step for plan names.",
            "learned": "Look at value distributions before grouping.",
            "differently": "Check every categorical column first.",
            **note,
        },
        "confirms_same_repo": True,
    }


def process(db, rnd_id, fdeps) -> str:
    return feedback_round.run(lambda: contextlib.nullcontext(db), rnd_id, fdeps)


def test_feedback_round_end_to_end(client, world, db, proposed, fdeps, gh, queue):
    token, ev = proposed
    own = db.scalar(
        select(m.DimensionScore).where(
            m.DimensionScore.evaluation_id == ev.id, m.DimensionScore.dimension == "ownership"
        )
    )

    fb = draft(client, world, ev)
    assert fb["status"] == "drafted" and [c["kind"] for c in fb["comments"]] == ["gap", "pushback", "stretch"]
    locked = fb["ownership_locked"]
    assert (locked["status"], locked["level"], locked["confidence"]) == (
        own.proposed_status, own.proposed_level, own.proposed_confidence,
    )  # fmt: skip
    gap = fb["comments"][0]
    assert gap["cited_refs"] and gap["ai_draft_md"] == gap["body_md"] and gap["expected_note"]
    call = db.get(m.LlmCall, fb["draft_llm_call_id"])
    assert (call.prompt_name, call.prompt_version, call.evaluation_id) == (
        "feedback_comments",
        "1.0.0",
        ev.id,
    )
    [mock] = fdeps.gateway.providers  # the API uses its own mock; the pipeline's never drafted comments
    assert not any(p == "feedback_comments" for p, _ in mock.calls)

    # A redraft keeps the original Ownership lock.
    assert draft(client, world, ev)["ownership_locked"] == locked

    # The comments are not visible to the candidate before sending.
    assert client.get(f"/c/{token}").json()["feedback"] is None

    edits = {
        "comments": [
            {
                "kind": c["kind"],
                "body_md": c["body_md"],
                "expected_note": c["expected_note"],
                "cited_refs": c["cited_refs"],
            }
            for c in fb["comments"]
        ]
    }
    edits["comments"][2]["body_md"] = feedback.TEMPLATES["stretch"]
    assert client.put(f"/evaluations/{ev.id}/feedback", headers=rev(world), json=edits).status_code == 200
    r = client.post(f"/evaluations/{ev.id}/feedback/send", headers=rev(world))
    assert r.status_code == 422 and "placeholders" in r.text
    edits["comments"][2]["body_md"] = "**3. A stretch question.** See E2. What must change first?"
    client.put(f"/evaluations/{ev.id}/feedback", headers=rev(world), json=edits)
    r = client.post(f"/evaluations/{ev.id}/feedback/send", headers=rev(world))
    assert r.status_code == 422 and "cannot see evidence refs" in r.text
    edits["comments"][2]["body_md"] = (
        "**3. A stretch question.** 40 staff will use this. What must change first?"
    )
    edits["comments"][1]["cited_refs"] = []
    edits["comments"][0]["expected_note"] = ""
    client.put(f"/evaluations/{ev.id}/feedback", headers=rev(world), json=edits)
    r = client.post(f"/evaluations/{ev.id}/feedback/send", headers=rev(world))
    assert r.status_code == 422 and "cite the evidence" in r.text and "expected-response note" in r.text
    edits["comments"][1]["cited_refs"] = fb["comments"][1]["cited_refs"]
    edits["comments"][0]["expected_note"] = "3: fixes plan case. 5: one normalise step, applied to names too."
    client.put(f"/evaluations/{ev.id}/feedback", headers=rev(world), json=edits)
    r = client.post(f"/evaluations/{ev.id}/feedback/send", headers=rev(world))
    assert r.status_code == 200, r.text
    assert r.json()["feedback"]["status"] == "sent"
    assert client.put(f"/evaluations/{ev.id}/feedback", headers=rev(world), json=edits).status_code == 409

    # The candidate sees the three comments, never the expected notes or evidence refs.
    view = client.get(f"/c/{token}").json()["feedback"]
    assert view["status"] == "open" and len(view["comments"]) == 3
    assert "40 staff" in view["comments"][2]["body_md"]
    assert not any(feedback.EVIDENCE_REF.search(c["body_md"]) for c in view["comments"])
    assert not {"expected_note", "cited_refs", "ai_draft_md"} & set(view["comments"][0])

    # Approval waits while the reply is open.
    assert "still open" in feedback.approval_blocker(db, ev)

    r = client.post(f"/c/{token}/feedback-reply", json=reply_body(view, learned=" "))
    assert r.status_code == 422 and "learning note" in r.text
    gh.push()
    r = client.post(f"/c/{token}/feedback-reply", json=reply_body(view))
    assert r.status_code == 200, r.text
    assert r.json()["feedback"]["status"] == "replied"
    rnd = feedback.round_for(db, ev)
    assert queue.feedback_rounds == [rnd.id]
    assert client.post(f"/c/{token}/feedback-reply", json=reply_body(view)).status_code == 409
    assert "being processed" in feedback.approval_blocker(db, ev)

    assert process(db, rnd.id, fdeps) == "processed"
    db.refresh(rnd)
    assert (rnd.part1_commit_sha, rnd.part2_commit_sha, rnd.history_rewritten) == (
        PART1_SHA,
        PART2_SHA,
        False,
    )
    assert feedback.approval_blocker(db, ev) is None

    items = db.scalars(select(m.EvidenceItem).where(m.EvidenceItem.evaluation_id == ev.id)).all()
    by_source: dict[str, list[m.EvidenceItem]] = {}
    for i in items:
        by_source.setdefault(i.source, []).append(i)
    assert len(by_source["feedback_replies"]) == 3 and len(by_source["learning_note"]) == 1
    diffs = {i.pointer: i for i in by_source["revision_diff"]}
    assert "modified: src/booking.py" in diffs["diff:part1..part2"].excerpt
    assert "added: tests/test_normalise.py" in diffs["diff:part1..part2"].excerpt
    assert "+def normalise(value):" in diffs["diff:src/booking.py"].excerpt
    assert "Asha" not in " ".join(i.excerpt for i in items)  # identity is redacted

    learn = db.scalar(
        select(m.DimensionScore).where(
            m.DimensionScore.evaluation_id == ev.id, m.DimensionScore.dimension == "learning"
        )
    )
    assert learn.proposed_status == "scored" and learn.decision == "pending"
    cited = db.scalars(
        select(m.EvidenceItem.source)
        .join(m.DimensionEvidence, m.DimensionEvidence.evidence_item_id == m.EvidenceItem.id)
        .where(m.DimensionEvidence.dimension_score_id == learn.id)
    ).all()
    assert cited and set(cited) <= {"feedback_replies", "revision_diff", "learning_note"}
    [prompt] = [
        p for purpose, p in mock.calls if purpose == "readiness_score" and "<dimension_key>learning" in p
    ]
    for banned in (
        "source=commit_history",
        "source=time_log",
        rnd.replied_at.isoformat()[:16],
        "2026-12-02T10",
    ):
        assert banned not in prompt

    wb = client.get(f"/review/{ev.id}", headers=rev(world)).json()
    assert wb["feedback"]["status"] == "processed" and wb["feedback"]["replied"]

    # Reprocessing replaces the feedback evidence instead of adding to it.
    rnd.status = "replied"
    db.flush()
    assert process(db, rnd.id, fdeps) == "processed"
    again = db.scalars(
        select(m.EvidenceItem).where(
            m.EvidenceItem.evaluation_id == ev.id, m.EvidenceItem.source == "feedback_replies"
        )
    ).all()
    assert len(again) == 3


def test_reply_window_closes_after_48_hours(client, world, db, proposed):
    token, ev = proposed
    draft(client, world, ev)
    reviewer = db.scalar(select(m.FeedbackRound.drafted_by).where(m.FeedbackRound.evaluation_id == ev.id))
    feedback.send(db, ev, reviewer_id=reviewer, now=datetime.now(UTC) - timedelta(hours=49))
    db.flush()
    view = client.get(f"/c/{token}").json()["feedback"]
    assert view["status"] == "closed"
    assert client.post(f"/c/{token}/feedback-reply", json=reply_body(view)).status_code == 410
    # No reply by the deadline does not block approval; Learning is decided without it.
    assert feedback.approval_blocker(db, ev) is None
    assert client.get(f"/review/{ev.id}", headers=rev(world)).json()["feedback"]["status"] == "no_reply"


def test_rewritten_history_is_noted_not_penalised(client, world, db, proposed, fdeps, gh):
    token, ev = proposed
    draft(client, world, ev)
    assert client.post(f"/evaluations/{ev.id}/feedback/send", headers=rev(world)).status_code == 200
    view = client.get(f"/c/{token}").json()["feedback"]
    gh.push(rewritten=True)
    assert client.post(f"/c/{token}/feedback-reply", json=reply_body(view)).status_code == 200
    rnd = feedback.round_for(db, ev)
    assert process(db, rnd.id, fdeps) == "processed"
    db.refresh(rnd)
    assert rnd.history_rewritten is True
    summary = db.scalar(
        select(m.EvidenceItem).where(
            m.EvidenceItem.evaluation_id == ev.id, m.EvidenceItem.pointer == "diff:part1..part2"
        )
    )
    assert summary.features["history_rewritten"] is True and "rewritten" in summary.excerpt


def test_withdrawn_candidate_cannot_reply(client, world, db, proposed):
    token, ev = proposed
    draft(client, world, ev)
    client.post(f"/evaluations/{ev.id}/feedback/send", headers=rev(world))
    view = client.get(f"/c/{token}").json()["feedback"]
    assert client.post(f"/c/{token}/withdraw").status_code == 200
    assert client.post(f"/c/{token}/feedback-reply", json=reply_body(view)).status_code == 409


def test_legacy_framework_has_no_feedback_round(client, world, db, legacy_framework, fdeps):
    from tests.test_pipeline import submit_fse1

    submit_fse1(client, world)
    ev = only_evaluation(db)
    assert run_with(db, ev.id, fdeps) == "proposed"
    assert client.post(f"/evaluations/{ev.id}/feedback/draft", headers=rev(world)).status_code == 409
    assert client.get(f"/review/{ev.id}", headers=rev(world)).json()["feedback"]["available"] is False


def test_diff_trees_reads_two_snapshots_statically(tmp_path):
    def tree(name: str, files: dict[str, str]) -> Tree:
        root = tmp_path / name
        for p, text in files.items():
            (root / p).parent.mkdir(parents=True, exist_ok=True)
            (root / p).write_text(text)
        return Tree(root, sorted(files))

    before = tree("a", {"app.py": "x = 1\n", "old.md": "gone\n", "same.txt": "same\n"})
    after = tree("b", {"app.py": "x = 2\n", "new.py": "y = 1\n", "same.txt": "same\n"})
    summary, *files = diff_trees(before, after)
    assert summary.source == "revision_diff" and summary.features["read_statically"] is True
    assert (
        summary.features["files_modified"],
        summary.features["files_added"],
        summary.features["files_removed"],
    ) == (1, 1, 1)
    assert {f.pointer for f in files} == {"diff:app.py", "diff:new.py", "diff:old.md"}
    assert "-x = 1" in next(f.excerpt for f in files if f.pointer == "diff:app.py")
