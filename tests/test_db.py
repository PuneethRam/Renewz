"""Database-level invariants. Run with RENEWZ_TEST_DATABASE_URL pointing at a disposable Postgres."""

import shutil
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from renewz_core import PIPELINE_VERSION
from renewz_core import models as m
from renewz_core.content import CONTENT_ROOT, load_assignments, load_framework
from renewz_core.content_sync import PublishedContentChanged, sync_content

pytestmark = pytest.mark.db

APE = {
    "problem_solving": 15,
    "product_intelligence": 20,
    "ai_leverage": 15,
    "technical_judgment": 20,
    "execution": 20,
    "communication": 10,
}


def _world(db, weights=APE):
    sync_content(db)
    fw = db.scalar(select(m.FrameworkVersion).where(m.FrameworkVersion.version == "1.0.0"))
    org = m.Org(name="Acme")
    user = m.AppUser(email=f"r{uuid.uuid4().hex[:6]}@renewz.test", name="Reviewer")
    db.add_all([org, user])
    db.flush()
    role = m.JobRole(org_id=org.id, title="AI PE", role_key="ai_product_engineer", jd_text="...")
    db.add(role)
    db.flush()
    cfg = m.RoleConfigVersion(job_role_id=role.id, version=1, framework_version_id=fw.id, weights=weights)
    db.add(cfg)
    db.flush()
    return org, user, cfg


def _evaluation(db, cfg, org):
    av = db.scalar(select(m.AssignmentVersion).join(m.Assignment).where(m.Assignment.code == "APE-1"))
    rv = db.scalar(select(m.RubricVersion).where(m.RubricVersion.assignment_version_id == av.id))
    ra = m.RoleAssignment(
        role_config_version_id=cfg.id, assignment_version_id=av.id, rubric_version_id=rv.id, followup_ids=[]
    )
    cand = m.Candidate(org_id=org.id, display_name="C", email="c@example.test")
    db.add_all([ra, cand])
    db.flush()
    inv = m.Invitation(
        candidate_id=cand.id,
        role_assignment_id=ra.id,
        token_hash=uuid.uuid4().hex,
        expires_at=datetime.now(UTC),
    )
    db.add(inv)
    db.flush()
    sub = m.Submission(invitation_id=inv.id, repo_url="https://github.com/x/y", writeup_md="w")
    db.add(sub)
    db.flush()
    ev = m.Evaluation(
        submission_id=sub.id,
        framework_version="1.0.0",
        role_config_id=cfg.id,
        role_config_version=1,
        assignment_id="APE-1",
        assignment_version="1.0.0",
        rubric_version="1.0.0",
        pipeline_version=PIPELINE_VERSION,
    )
    db.add(ev)
    db.flush()
    return ev, inv


def test_content_sync_is_idempotent(db):
    first = sync_content(db)
    assert {"framework@1.0.0", "framework@2.0.0", "TWF-1@1.0.0"} <= set(first.created)
    assert len(first.created) == 10
    second = sync_content(db)
    assert second.created == [] and len(second.unchanged) == 10
    assert db.scalar(select(text("count(*)")).select_from(m.FollowupQuestion.__table__)) == 34


def test_editing_published_content_is_refused(db, tmp_path):
    sync_content(db)
    root = tmp_path / "content"
    shutil.copytree(CONTENT_ROOT, root)
    p = root / "assignments" / "APE-1" / "1.0.0.yaml"
    p.write_text(p.read_text().replace("Time box", "Timebox", 1))
    load_framework.cache_clear()
    load_assignments.cache_clear()
    try:
        with pytest.raises(PublishedContentChanged):
            sync_content(db, root)
    finally:
        load_framework.cache_clear()
        load_assignments.cache_clear()


@pytest.mark.parametrize(
    "weights",
    [
        {**APE, "communication": 4, "execution": 26},  # below 5
        {**APE, "communication": 36, "execution": -6},  # above 35
        {**APE, "communication": 11},  # total 101
        {k: v for k, v in APE.items() if k != "communication"},
    ],
)
def test_db_rejects_invalid_weights(db, weights):
    with pytest.raises(IntegrityError), db.begin_nested():
        _world(db, weights)


def test_llm_proposal_cannot_be_high_confidence(db):
    org, _, cfg = _world(db)
    ev, _ = _evaluation(db, cfg, org)
    db.add(
        m.DimensionScore(
            evaluation_id=ev.id,
            dimension="execution",
            proposed_level=3,
            proposed_status="scored",
            proposed_confidence="high",
        )
    )
    with pytest.raises(IntegrityError), db.begin_nested():
        db.flush()


def test_review_override_needs_reason_and_is_append_only(db):
    org, user, cfg = _world(db)
    ev, inv = _evaluation(db, cfg, org)
    ds = m.DimensionScore(
        evaluation_id=ev.id,
        dimension="execution",
        proposed_level=3,
        proposed_status="scored",
        proposed_confidence="medium",
    )
    db.add(ds)
    db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(
            m.ReviewOverride(
                dimension_score_id=ds.id,
                reviewer_id=user.id,
                field="level",
                from_value="3",
                to_value="2",
                reason="  ",
            )
        )
        db.flush()
    ov = m.ReviewOverride(
        dimension_score_id=ds.id,
        reviewer_id=user.id,
        field="level",
        from_value="3",
        to_value="2",
        reason="Tests were trivial",
    )
    consent = m.ConsentRecord(invitation_id=inv.id, purpose="assessment", granted=True, notice_version="1")
    db.add_all([ov, consent])
    db.flush()
    for stmt in (
        "UPDATE review_override SET reason = 'changed'",
        "DELETE FROM review_override",
        "UPDATE consent_record SET granted = false",
        "DELETE FROM consent_record",
    ):
        with pytest.raises(DBAPIError, match="append-only"), db.begin_nested():
            db.execute(text(stmt))


def test_locked_config_requires_timestamp(db):
    _, _, cfg = _world(db)
    cfg.status = "locked"
    with pytest.raises(IntegrityError), db.begin_nested():
        db.flush()
