"""Structural guarantees: no code execution path, no ranking/rejection/D7 in the schema."""

import importlib.util
import sys

from renewz_core import models as m

from .conftest import ROOT

spec = importlib.util.spec_from_file_location("no_exec_guard", ROOT / "scripts" / "no_exec_guard.py")
guard = importlib.util.module_from_spec(spec)
sys.modules["no_exec_guard"] = guard
spec.loader.exec_module(guard)


def test_repo_passes_no_exec_guard():
    assert guard.main(guard.GUARDED) == 0


def test_guard_catches_process_execution(tmp_path):
    for i, src in enumerate(
        [
            "import subprocess",
            "from subprocess import run",
            "import os\nos.system('ls')",
            "from os import popen",
            "import asyncio\nasyncio.create_subprocess_exec('x')",
            "exec('1')",
        ]
    ):
        f = tmp_path / f"bad{i}.py"
        f.write_text(src)
    bad_dir = ROOT / "tests" / "_tmp_guard"
    bad_dir.mkdir(exist_ok=True)
    try:
        for f in tmp_path.glob("*.py"):
            (bad_dir / f.name).write_text(f.read_text())
            assert guard.check(bad_dir / f.name), f.read_text()
    finally:
        for f in bad_dir.glob("*.py"):
            f.unlink()
        bad_dir.rmdir()


def test_dimension_enum_has_exactly_six_and_no_d7():
    assert list(m.DimensionEnum.enums) == [
        "problem_solving",
        "product_intelligence",
        "ai_leverage",
        "technical_judgment",
        "execution",
        "communication",
    ]


def test_no_reject_ranking_or_cutoff_columns_anywhere():
    banned = ("reject", "rank", "percentile", "cutoff", "cut_off", "threshold", "work_style", "personality")
    for table in m.Base.metadata.tables.values():
        for col in table.columns:
            assert not any(b in col.name for b in banned), f"{table.name}.{col.name}"
    for enum in (m.Invitation.__table__.c.status.type, m.Evaluation.__table__.c.status.type):
        assert not any("reject" in v for v in enum.enums)


def test_evaluation_version_columns_are_not_null():
    cols = m.Evaluation.__table__.c
    for name in (
        "framework_version",
        "role_config_id",
        "role_config_version",
        "assignment_id",
        "assignment_version",
        "rubric_version",
        "pipeline_version",
    ):
        assert cols[name].nullable is False, name
    llm = m.LlmCall.__table__.c
    for name in ("model_provider", "model_id", "prompt_name", "prompt_version", "prompt_sha256"):
        assert llm[name].nullable is False, name
