import pytest
import yaml
from fastapi.testclient import TestClient

from renewz_api.main import app
from renewz_core import DIMENSIONS, READINESS_DIMENSIONS
from renewz_core.content import (
    CONTENT_ROOT,
    Framework,
    attachment_bytes,
    content_sha256,
    load_assignments,
    load_framework,
)


def test_framework_loads_with_six_dimensions_and_no_d7():
    fw = load_framework("1.0.0")
    assert tuple(d.key for d in fw.dimensions) == DIMENSIONS
    assert len(DIMENSIONS) == 6
    assert fw.confidence.llm_max == "medium"
    assert (fw.employer_controls.weight_min, fw.employer_controls.weight_max) == (5, 35)


def test_default_role_weights_match_ren3():
    fw = load_framework("1.0.0")
    assert fw.roles["ai_product_engineer"].default_weights["product_intelligence"] == 20
    assert fw.roles["full_stack_engineer"].default_weights["technical_judgment"] == 25


def test_library_covers_both_roles_on_both_frameworks():
    assignments = load_assignments()
    assert sorted(a.ref for a in assignments) == [
        "APE-1@1.0.0",
        "APE-2@1.0.0",
        "APE-3@1.0.0",
        "FSE-1@1.0.0",
        "FSE-2@1.0.0",
        "FSE-3@1.0.0",
        "TWF-1@1.0.0",
        "TWF-2@1.0.0",
    ]
    for a in assignments:
        assert set(a.rubric) == set(DIMENSIONS)
        assert a.time_box_minutes <= 240
        if a.framework_version == "1.0.0":
            expected = "ai_product_engineer" if a.code.startswith("APE") else "full_stack_engineer"
            assert a.role_key == expected
            assert "AI_USAGE.md" in a.brief_md and "DECISIONS.md" in a.brief_md
            assert a.readiness_rubric == {} and a.attachments == []
        else:
            assert set(a.readiness_rubric) == set(READINESS_DIMENSIONS)
            assert a.time_box_minutes == 40  # pilot kit v0.6.0 Part 1
    roles = {a.role_key for a in assignments if a.framework_version == "2.0.0"}
    assert roles == {"ai_product_engineer", "full_stack_engineer"}


def test_framework_2_scores_ownership_and_learning_under_the_approved_rules():
    fw = load_framework("2.0.0")
    assert fw.scored_dimensions == READINESS_DIMENSIONS + DIMENSIONS
    assert [d.key for d in fw.dimensions] == list(DIMENSIONS)  # technical dimensions unchanged
    v1 = load_framework("1.0.0")
    assert [d.model_dump() for d in fw.dimensions] == [d.model_dump() for d in v1.dimensions]
    assert fw.roles == load_framework("1.0.0").roles  # weights still cover the six technical dimensions
    policy = fw.readiness_policy
    assert policy.final_needs_live_evidence and policy.max_written_adjustment == 1
    assert {"commit_history", "time_log"} <= set(policy.excluded_sources)
    for d in fw.readiness_dimensions:
        assert not set(d.written_sources) & set(policy.excluded_sources)
    assert any("personality" in x for x in policy.not_allowed)
    assert any("hours" in x for x in policy.never_measured)
    assert fw.confidence.llm_max == "medium"
    assert not load_framework("1.0.0").readiness_dimensions


def test_framework_1_hash_is_unchanged_by_the_new_optional_fields():
    # Published 2026-12-04; a different hash would make sync refuse every existing database.
    assert content_sha256(load_framework("1.0.0")) == (
        "07481740ca39e024b9e71f0605383bb58e2069416bf2b5108776f15146fdd334"
    )


def test_trackwise_data_file_is_the_pilot_dataset():
    [a] = [a for a in load_assignments() if a.code == "TWF-1"]
    data = attachment_bytes(a, "trackwise-feedback.csv")
    assert data.startswith(b"id,submitted_at,customer,plan,channel,feedback")
    assert a.attachments[0].sha256.startswith("77dcbde3")
    with pytest.raises(KeyError):
        attachment_bytes(a, "../1.0.0.yaml")


def test_framework_rejects_readiness_without_a_policy_or_extra_traits():
    raw = yaml.safe_load((CONTENT_ROOT / "framework" / "2.0.0.yaml").read_text())
    Framework.model_validate(raw)
    no_policy = {**raw, "readiness_policy": None}
    with pytest.raises(ValueError):
        Framework.model_validate(no_policy)
    extra = {**raw, "readiness_dimensions": [*raw["readiness_dimensions"], raw["readiness_dimensions"][0]]}
    with pytest.raises(ValueError):
        Framework.model_validate(extra)


def test_framework_rejects_a_seventh_dimension():
    raw = yaml.safe_load((CONTENT_ROOT / "framework" / "1.0.0.yaml").read_text())
    raw["dimensions"].append({**raw["dimensions"][0], "key": "work_style"})
    with pytest.raises(ValueError):
        Framework.model_validate(raw)


def test_framework_rejects_invalid_default_weights():
    raw = yaml.safe_load((CONTENT_ROOT / "framework" / "1.0.0.yaml").read_text())
    raw["roles"]["full_stack_engineer"]["default_weights"]["execution"] = 40
    with pytest.raises(ValueError):
        Framework.model_validate(raw)


def test_content_api():
    client = TestClient(app)
    assert client.get("/health").json()["status"] == "ok"
    fse = client.get("/assignments", params={"role_key": "full_stack_engineer"}).json()
    assert [a["code"] for a in fse] == ["FSE-1", "FSE-2", "FSE-3", "TWF-2"]
    a = client.get("/assignments/APE-1/1.0.0").json()
    assert a["rubric"]["ai_leverage"]["L3"].startswith("Structured output")
    assert client.get("/assignments/APE-9/1.0.0").status_code == 404
    assert client.get("/framework/9.9.9").status_code == 404
