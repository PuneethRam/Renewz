import pytest
import yaml
from fastapi.testclient import TestClient

from renewz_api.main import app
from renewz_core import DIMENSIONS
from renewz_core.content import CONTENT_ROOT, Framework, load_assignments, load_framework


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


def test_six_library_assignments_cover_both_roles():
    assignments = load_assignments()
    assert sorted(a.ref for a in assignments) == [
        "APE-1@1.0.0",
        "APE-2@1.0.0",
        "APE-3@1.0.0",
        "FSE-1@1.0.0",
        "FSE-2@1.0.0",
        "FSE-3@1.0.0",
    ]
    for a in assignments:
        assert a.role_key == ("ai_product_engineer" if a.code.startswith("APE") else "full_stack_engineer")
        assert set(a.rubric) == set(DIMENSIONS)
        assert a.time_box_minutes <= 240
        assert "AI_USAGE.md" in a.brief_md and "DECISIONS.md" in a.brief_md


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
    assert [a["code"] for a in fse] == ["FSE-1", "FSE-2", "FSE-3"]
    a = client.get("/assignments/APE-1/1.0.0").json()
    assert a["rubric"]["ai_leverage"]["L3"].startswith("Structured output")
    assert client.get("/assignments/APE-9/1.0.0").status_code == 404
    assert client.get("/framework/9.9.9").status_code == 404
