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

from renewz_core import DIMENSIONS, READINESS_DIMENSIONS

CONTENT_ROOT = Path(os.environ.get("RENEWZ_CONTENT_ROOT", Path(__file__).resolve().parents[3] / "content"))

DimensionKey = Literal[
    "problem_solving",
    "product_intelligence",
    "ai_leverage",
    "technical_judgment",
    "execution",
    "communication",
]
ReadinessKey = Literal["ownership", "learning"]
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


class ReadinessDimension(BaseModel):
    """An observed work behaviour (framework 2.0.0). Two anchor sets, from the approved pilot kit:

    - `written_anchors` (W): what the AI may propose from the written work. Diagnostic only.
    - `live_anchors` (L): what the reviewer scores from live-session notes. A final score needs them.
    """

    key: ReadinessKey
    code: str
    name: str
    definition: str
    note: str | None = None
    written_sources: list[str] = Field(min_length=1)
    live_steps: list[str] = Field(min_length=1)
    written_anchors: dict[int, str]
    live_anchors: dict[int, str]
    not_evidence: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _five_anchors(self) -> ReadinessDimension:
        for name in ("written_anchors", "live_anchors"):
            if sorted(getattr(self, name)) != [1, 2, 3, 4, 5]:
                raise ValueError(f"{self.key}: {name} must cover levels 1-5")
        return self


class ReadinessPolicy(BaseModel):
    """How readiness scores are combined and what is never measured (framework 2.0.0 §2)."""

    final_needs_live_evidence: bool
    max_written_adjustment: int = Field(ge=0, le=2)
    allowed: list[str]
    not_allowed: list[str]
    never_measured: list[str]
    excluded_sources: list[str]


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
    readiness_dimensions: list[ReadinessDimension] = Field(default_factory=list)
    readiness_policy: ReadinessPolicy | None = None

    @model_validator(mode="after")
    def _check(self) -> Framework:
        if tuple(d.key for d in self.dimensions) != DIMENSIONS:
            raise ValueError("framework must define exactly the six technical dimensions, in order")
        readiness = tuple(d.key for d in self.readiness_dimensions)
        if readiness not in ((), READINESS_DIMENSIONS):
            raise ValueError("readiness dimensions must be exactly ownership and learning, in order")
        if bool(readiness) != (self.readiness_policy is not None):
            raise ValueError("readiness dimensions and the readiness policy come together")
        unknown = [
            s for d in self.readiness_dimensions for s in d.written_sources if s not in self.evidence_sources
        ]
        if unknown:
            raise ValueError(f"readiness written sources not in evidence_sources: {', '.join(unknown)}")
        from renewz_core.rules import validate_weights  # local import avoids a cycle

        for key, role in self.roles.items():
            errors = validate_weights(role.default_weights, self.employer_controls)
            if errors:
                raise ValueError(f"default weights for {key} invalid: {errors}")
        return self

    def dimension(self, key: str) -> Dimension:
        return next(d for d in self.dimensions if d.key == key)

    def readiness(self, key: str) -> ReadinessDimension:
        return next(d for d in self.readiness_dimensions if d.key == key)

    @property
    def scored_dimensions(self) -> tuple[str, ...]:
        """Readiness first (when this framework has it), then the six technical dimensions."""
        return tuple(d.key for d in self.readiness_dimensions) + DIMENSIONS

    def is_readiness(self, key: str) -> bool:
        return any(d.key == key for d in self.readiness_dimensions)


class RubricRow(BaseModel):
    L2: str
    L3: str
    L5: str


class Attachment(BaseModel):
    """A data file the candidate receives with the brief, stored next to the assignment version."""

    name: str = Field(pattern=r"^[A-Za-z0-9._-]{1,80}$")
    media_type: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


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
    readiness_rubric: dict[ReadinessKey, RubricRow] = Field(default_factory=dict)
    attachments: list[Attachment] = Field(default_factory=list)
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


ADDED_AFTER_1_0_0 = ("readiness_dimensions", "readiness_policy", "readiness_rubric", "attachments")


def content_sha256(data: BaseModel) -> str:
    """Stable hash of validated content, used to detect edits to a published version."""
    dumped = data.model_dump(mode="json")
    # Fields added after 1.0.0 was published are left out while empty, so old hashes stay valid.
    for key in ADDED_AFTER_1_0_0:
        if key in dumped and dumped[key] in (None, [], {}):
            del dumped[key]
    canonical = json.dumps(dumped, sort_keys=True, ensure_ascii=False)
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
        if set(a.readiness_rubric) != {d.key for d in fw.readiness_dimensions}:
            raise ValueError(f"{a.ref}: readiness rubric must match framework {fw.version}")
        for att in a.attachments:
            data = (path.parent / "files" / a.version / att.name).read_bytes()
            if hashlib.sha256(data).hexdigest() != att.sha256:
                raise ValueError(f"{a.ref}: attachment {att.name} does not match its sha256")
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


def attachment_bytes(a: Assignment, name: str, root: Path = CONTENT_ROOT) -> bytes:
    """The verified bytes of one attachment (load_assignments already checked the hash)."""
    if name not in {att.name for att in a.attachments}:
        raise KeyError(f"{a.ref} has no attachment {name!r}")
    return (root / "assignments" / a.code / "files" / a.version / name).read_bytes()


def get_assignment(code: str, version: str, root: Path = CONTENT_ROOT) -> Assignment:
    for a in load_assignments(root):
        if a.code == code and a.version == version:
            return a
    raise KeyError(f"{code}@{version}")
