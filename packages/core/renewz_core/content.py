"""Load and validate versioned framework and assignment content from `content/`.

Content is versioned in git. `scripts/sync_content.py` writes it into immutable
database rows; a published (name, version) whose hash changes is an error.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from renewz_core import DIMENSIONS

CONTENT_ROOT = Path(os.environ.get("RENEWZ_CONTENT_ROOT", Path(__file__).resolve().parents[3] / "content"))

DimensionKey = Literal[
    "problem_solving",
    "product_intelligence",
    "ai_leverage",
    "technical_judgment",
    "execution",
    "communication",
]
SEMVER = re.compile(r"\d+\.\d+\.\d+")
RoleKey = Literal["ai_product_engineer", "full_stack_engineer"]
Segment = Literal["explain", "change", "debug", "defend"]


class Dimension(BaseModel):
    key: DimensionKey
    code: str
    name: str
    definition: str
    note: str | None = None
    behaviours: list[str]
    anchors: dict[int, str]

    @model_validator(mode="after")
    def _five_anchors(self) -> Dimension:
        if sorted(self.anchors) != [1, 2, 3, 4, 5]:
            raise ValueError(f"{self.key}: anchors must cover levels 1-5")
        return self


class Role(BaseModel):
    name: str
    default_weights: dict[DimensionKey, int]


class EmployerControls(BaseModel):
    weight_min: int
    weight_max: int
    weight_total: int
    max_subfocus_per_dimension: int
    max_time_box_minutes: int


class HighConfidenceRule(BaseModel):
    min_items: int
    min_source_types: int
    one_of_sources: list[str]


class ConfidenceRules(BaseModel):
    levels: list[str]
    llm_max: Literal["low", "medium", "high"]
    high_requires: HighConfidenceRule
    incomplete_evidence_threshold: int


class Framework(BaseModel):
    id: str
    version: str
    scale: dict[int, dict[str, str]]
    evidence_sources: dict[str, str]
    never_evidence: list[str]
    dimensions: list[Dimension]
    roles: dict[RoleKey, Role]
    employer_controls: EmployerControls
    confidence: ConfidenceRules

    @model_validator(mode="after")
    def _check(self) -> Framework:
        if tuple(d.key for d in self.dimensions) != DIMENSIONS:
            raise ValueError("framework must define exactly the six scored dimensions, in order")
        from renewz_core.rules import validate_weights  # local import avoids a cycle

        for key, role in self.roles.items():
            errors = validate_weights(role.default_weights, self.employer_controls)
            if errors:
                raise ValueError(f"default weights for {key} invalid: {errors}")
        return self

    def dimension(self, key: str) -> Dimension:
        return next(d for d in self.dimensions if d.key == key)


class RubricRow(BaseModel):
    L2: str
    L3: str
    L5: str


class Assignment(BaseModel):
    code: str
    version: str
    framework_version: str
    rubric_version: str
    role_key: RoleKey
    title: str
    time_box_minutes: int = Field(gt=0, le=240)
    primary_signals: list[DimensionKey]
    brief_md: str
    rubric: dict[DimensionKey, RubricRow]
    followups: list[str] = Field(min_length=3)
    followups_to_ask: int
    verification: dict[Segment, str]

    @model_validator(mode="after")
    def _check(self) -> Assignment:
        if set(self.rubric) != set(DIMENSIONS):
            raise ValueError(f"{self.code}: rubric must cover all six dimensions")
        if set(self.verification) != {"explain", "change", "debug", "defend"}:
            raise ValueError(f"{self.code}: verification guide must cover all four segments")
        return self

    @property
    def ref(self) -> str:
        return f"{self.code}@{self.version}"


def content_sha256(data: BaseModel) -> str:
    """Stable hash of validated content, used to detect edits to a published version."""
    canonical = json.dumps(data.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@lru_cache
def load_framework(version: str = "1.0.0", root: Path = CONTENT_ROOT) -> Framework:
    if not SEMVER.fullmatch(version):
        raise FileNotFoundError(f"invalid framework version {version!r}")
    fw = Framework.model_validate(_load_yaml(root / "framework" / f"{version}.yaml"))
    if fw.version != version:
        raise ValueError(f"framework file {version}.yaml declares version {fw.version}")
    return fw


@lru_cache
def load_assignments(root: Path = CONTENT_ROOT) -> tuple[Assignment, ...]:
    out = []
    for path in sorted((root / "assignments").glob("*/*.yaml")):
        a = Assignment.model_validate(_load_yaml(path))
        if (a.code, a.version) != (path.parent.name, path.stem):
            raise ValueError(f"{path}: code/version do not match file location")
        fw = load_framework(a.framework_version, root)
        if a.time_box_minutes > fw.employer_controls.max_time_box_minutes:
            raise ValueError(f"{a.ref}: time box exceeds framework maximum")
        out.append(a)
    return tuple(out)


class Notice(BaseModel):
    purpose: str
    version: str
    body_md: str
    sha256: str


@lru_cache
def load_notice(purpose: str, version: str, root: Path = CONTENT_ROOT) -> Notice:
    """Candidate-facing consent notice, versioned like other content."""
    if not SEMVER.fullmatch(version) or not re.fullmatch(r"[a-z_]+", purpose):
        raise FileNotFoundError(f"invalid notice {purpose}@{version}")
    body = (root / "notices" / purpose / f"{version}.md").read_text(encoding="utf-8")
    return Notice(
        purpose=purpose, version=version, body_md=body, sha256=hashlib.sha256(body.encode()).hexdigest()
    )


def get_assignment(code: str, version: str, root: Path = CONTENT_ROOT) -> Assignment:
    for a in load_assignments(root):
        if a.code == code and a.version == version:
            return a
    raise KeyError(f"{code}@{version}")
