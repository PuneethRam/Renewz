"""Employer flow: JD → framework draft → edit → assignment selection → invitation.

Lock rule (framework §4): a role configuration locks when the first candidate is
invited. Any later edit creates `version + 1`, so every candidate is assessed against
the exact configuration they were invited under.
"""

from __future__ import annotations

import json
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import select
from sqlalchemy.orm import Session

from renewz_core import audit
from renewz_core import models as m
from renewz_core.auth import hash_invite_token
from renewz_core.content import Assignment, DimensionKey, Framework, load_assignments, load_framework
from renewz_core.errors import Conflict, Invalid, NotFound
from renewz_core.llm import AllProvidersFailed, Gateway, LlmCallRecord
from renewz_core.prompts import ROLE_CONFIG_DRAFT, ensure_prompt_version
from renewz_core.rules import validate_weights
from renewz_core.settings import Settings

CURRENT_FRAMEWORK = "1.0.0"
SUBFOCUS_MAX_CHARS = 200


class ResponsibilityMapping(BaseModel):
    responsibility: str = Field(min_length=1, max_length=300)
    dimensions: list[DimensionKey] = Field(min_length=1, max_length=3)


class RoleConfigInput(BaseModel):
    weights: dict[str, StrictInt]
    subfocus: dict[DimensionKey, list[str]] = Field(default_factory=dict)
    responsibility_map: list[ResponsibilityMapping] = Field(default_factory=list, max_length=30)


class RoleConfigDraft(BaseModel):
    """LLM output schema for `role_config_draft`."""

    responsibilities: list[ResponsibilityMapping] = Field(min_length=1, max_length=20)
    weights: dict[str, StrictInt]
    subfocus: dict[DimensionKey, list[str]] = Field(default_factory=dict)
    rationale: str = Field(default="", max_length=2000)


def config_errors(weights: dict[str, int], subfocus: dict[str, list[str]], fw: Framework) -> list[str]:
    errors = validate_weights(weights, fw.employer_controls)
    limit = fw.employer_controls.max_subfocus_per_dimension
    for dim, notes in subfocus.items():
        if len(notes) > limit:
            errors.append(f"{dim}: at most {limit} subfocus notes")
        if any(not n.strip() or len(n) > SUBFOCUS_MAX_CHARS for n in notes):
            errors.append(f"{dim}: subfocus notes must be 1-{SUBFOCUS_MAX_CHARS} characters")
    return errors


# ---------------------------------------------------------------- roles and configs


def create_role(
    session: Session, *, org_id: uuid.UUID, title: str, role_key: str, jd_text: str, actor_id: uuid.UUID
) -> m.JobRole:
    role = m.JobRole(org_id=org_id, title=title, role_key=role_key, jd_text=jd_text)
    session.add(role)
    session.flush()
    audit.record(
        session, action="role.created", entity="job_role", entity_id=role.id, org_id=org_id, actor_id=actor_id
    )
    return role


def get_role(session: Session, role_id: uuid.UUID) -> m.JobRole:
    role = session.get(m.JobRole, role_id)
    if role is None:
        raise NotFound("role not found")
    return role


def latest_config(session: Session, role: m.JobRole) -> m.RoleConfigVersion | None:
    return session.scalar(
        select(m.RoleConfigVersion)
        .where(m.RoleConfigVersion.job_role_id == role.id)
        .order_by(m.RoleConfigVersion.version.desc())
        .limit(1)
    )


def role_assignment_for(session: Session, cfg: m.RoleConfigVersion) -> m.RoleAssignment | None:
    return session.scalar(select(m.RoleAssignment).where(m.RoleAssignment.role_config_version_id == cfg.id))


def _framework_row(session: Session, version: str) -> m.FrameworkVersion:
    row = session.scalar(select(m.FrameworkVersion).where(m.FrameworkVersion.version == version))
    if row is None:
        raise Conflict(f"framework {version} is not synced; run scripts/sync_content.py")
    return row


def editable_config(session: Session, role: m.JobRole) -> m.RoleConfigVersion:
    """The draft to edit: the latest draft, or a new version copied from a locked one."""
    latest = latest_config(session, role)
    if latest is not None and latest.status == "draft":
        return latest
    if latest is None:
        fw = load_framework(CURRENT_FRAMEWORK)
        cfg = m.RoleConfigVersion(
            job_role_id=role.id,
            version=1,
            framework_version_id=_framework_row(session, CURRENT_FRAMEWORK).id,
            weights=dict(fw.roles[role.role_key].default_weights),
            subfocus={},
            responsibility_map=[],
        )
        session.add(cfg)
        session.flush()
        return cfg
    cfg = m.RoleConfigVersion(
        job_role_id=role.id,
        version=latest.version + 1,
        framework_version_id=latest.framework_version_id,
        weights=dict(latest.weights),
        subfocus=dict(latest.subfocus),
        responsibility_map=list(latest.responsibility_map),
    )
    session.add(cfg)
    session.flush()
    prev = role_assignment_for(session, latest)
    if prev is not None:
        session.add(
            m.RoleAssignment(
                role_config_version_id=cfg.id,
                assignment_version_id=prev.assignment_version_id,
                rubric_version_id=prev.rubric_version_id,
                followup_ids=list(prev.followup_ids),
                selection_rationale=prev.selection_rationale,
            )
        )
        session.flush()
    return cfg


def _framework_for(session: Session, cfg: m.RoleConfigVersion) -> Framework:
    return load_framework(session.get(m.FrameworkVersion, cfg.framework_version_id).version)


def update_config(
    session: Session, role: m.JobRole, data: RoleConfigInput, *, actor_id: uuid.UUID
) -> m.RoleConfigVersion:
    cfg = editable_config(session, role)
    errors = config_errors(data.weights, data.subfocus, _framework_for(session, cfg))
    if errors:
        raise Invalid(errors)
    cfg.weights = dict(data.weights)
    cfg.subfocus = {k: list(v) for k, v in data.subfocus.items() if v}
    cfg.responsibility_map = [r.model_dump() for r in data.responsibility_map]
    session.flush()
    audit.record(
        session,
        action="role_config.updated",
        entity="role_config_version",
        entity_id=cfg.id,
        org_id=role.org_id,
        actor_id=actor_id,
        data={"version": cfg.version, "weights": cfg.weights},
    )
    return cfg


def _persist_llm_calls(session: Session, records: list[LlmCallRecord]) -> list[m.LlmCall]:
    rows = [
        m.LlmCall(
            evaluation_id=None,
            purpose=r.purpose,
            model_provider=r.model_provider,
            model_id=r.model_id,
            prompt_name=r.prompt_name,
            prompt_version=r.prompt_version,
            prompt_sha256=r.prompt_sha256,
            input_tokens=r.input_tokens,
            output_tokens=r.output_tokens,
            latency_ms=r.latency_ms,
            cost_usd_micros=r.cost_usd_micros,
            status=r.status,
            error=r.error,
        )
        for r in records
    ]
    session.add_all(rows)
    session.flush()
    return rows


def draft_framework(
    session: Session, role: m.JobRole, gateway: Gateway, *, actor_id: uuid.UUID
) -> tuple[m.RoleConfigVersion, str | None]:
    """Ask the LLM for a draft configuration. Returns (config, rationale or None if the LLM failed).

    If every provider fails, the editable draft keeps its current (default) weights so
    the employer can still configure the role by hand. Only the JD is sent; no candidate data.
    """
    cfg = editable_config(session, role)
    fw = _framework_for(session, cfg)
    controls = fw.employer_controls
    ensure_prompt_version(session, ROLE_CONFIG_DRAFT, RoleConfigDraft.model_json_schema())
    variables = {
        "role_name": fw.roles[role.role_key].name,
        "dimension_keys": ", ".join(d.key for d in fw.dimensions),
        "weight_min": str(controls.weight_min),
        "weight_max": str(controls.weight_max),
        "weight_total": str(controls.weight_total),
        "max_subfocus": str(controls.max_subfocus_per_dimension),
        "dimensions": "\n".join(f"- {d.key} ({d.name}): {d.definition}" for d in fw.dimensions),
        "default_weights": json.dumps(fw.roles[role.role_key].default_weights),
        "jd_text": role.jd_text,
    }
    try:
        draft, records = gateway.complete_structured(
            purpose="role_config_draft",
            prompt=ROLE_CONFIG_DRAFT,
            variables=variables,
            output=RoleConfigDraft,
            validate=lambda d: config_errors(d.weights, d.subfocus, fw),
        )
    except AllProvidersFailed as exc:
        _persist_llm_calls(session, exc.records)
        audit.record(
            session,
            action="role_config.draft_failed",
            entity="role_config_version",
            entity_id=cfg.id,
            org_id=role.org_id,
            actor_id=actor_id,
        )
        return cfg, None
    rows = _persist_llm_calls(session, records)
    cfg.weights = dict(draft.weights)
    cfg.subfocus = {k: list(v) for k, v in draft.subfocus.items() if v}
    cfg.responsibility_map = [r.model_dump() for r in draft.responsibilities]
    cfg.draft_llm_call_id = rows[-1].id
    session.flush()
    audit.record(
        session,
        action="role_config.drafted",
        entity="role_config_version",
        entity_id=cfg.id,
        org_id=role.org_id,
        actor_id=actor_id,
        data={"llm_call_id": str(rows[-1].id), "version": cfg.version},
    )
    return cfg, draft.rationale


# ---------------------------------------------------------------- assignment selection

_WORD = re.compile(r"[a-z][a-z0-9+-]{3,}")


def assignment_options(session: Session, role: m.JobRole) -> list[dict]:
    """Library assignments for this role, best fit first (selection only; founder decision 2026-12-04).

    Fit is deterministic: the share of the employer's weight on the assignment's primary
    signals, then JD keyword overlap with the brief. No LLM call is made here.
    """
    cfg = latest_config(session, role)
    if cfg is None:
        raise Conflict("draft or save a framework configuration first")
    fw_version = session.get(m.FrameworkVersion, cfg.framework_version_id).version
    jd_words = set(_WORD.findall(role.jd_text.lower()))
    options = []
    for a in load_assignments():
        if a.role_key != role.role_key or a.framework_version != fw_version:
            continue
        signal_weight = sum(cfg.weights[d] for d in a.primary_signals)
        overlap = sorted(jd_words & set(_WORD.findall(f"{a.title} {a.brief_md}".lower())))
        options.append((signal_weight, len(overlap), a, overlap))
    options.sort(key=lambda o: (-o[0], -o[1], o[2].code))
    out = []
    for i, (signal_weight, _n, a, overlap) in enumerate(options):
        out.append(
            {
                "code": a.code,
                "version": a.version,
                "rubric_version": a.rubric_version,
                "title": a.title,
                "time_box_minutes": a.time_box_minutes,
                "primary_signals": list(a.primary_signals),
                "recommended": i == 0,
                "rationale": _rationale(a, signal_weight, overlap),
                "brief_md": a.brief_md,
                "rubric": {k: v.model_dump() for k, v in a.rubric.items()},
                "followups": [{"ordinal": n, "text": q} for n, q in enumerate(a.followups, start=1)],
                "followups_to_ask": a.followups_to_ask,
            }
        )
    return out


def _rationale(a: Assignment, signal_weight: int, overlap: list[str]) -> str:
    text = f"Primary signals ({', '.join(a.primary_signals)}) carry {signal_weight}% of this role's weight."
    if overlap:
        text += f" Shares JD terms: {', '.join(overlap[:8])}."
    return text


def select_assignment(
    session: Session,
    role: m.JobRole,
    *,
    code: str,
    version: str,
    followup_ordinals: list[int] | None,
    actor_id: uuid.UUID,
) -> m.RoleAssignment:
    if latest_config(session, role) is None:
        raise Conflict("draft or save a framework configuration first")
    options = {(o["code"], o["version"]): o for o in assignment_options(session, role)}
    option = options.get((code, version))
    if option is None:
        raise Invalid(f"{code}@{version} is not a library assignment for this role")
    n = option["followups_to_ask"]
    ordinals = followup_ordinals or list(range(1, n + 1))
    valid = {f["ordinal"] for f in option["followups"]}
    if len(ordinals) != n or len(set(ordinals)) != n or not set(ordinals) <= valid:
        raise Invalid(f"choose exactly {n} distinct follow-up questions from {sorted(valid)}")

    cfg = editable_config(session, role)
    av = session.scalar(
        select(m.AssignmentVersion)
        .join(m.Assignment)
        .where(m.Assignment.code == code, m.AssignmentVersion.version == version)
    )
    if av is None:
        raise Conflict(f"{code}@{version} is not synced; run scripts/sync_content.py")
    rv = session.scalar(
        select(m.RubricVersion).where(
            m.RubricVersion.assignment_version_id == av.id,
            m.RubricVersion.version == option["rubric_version"],
        )
    )
    by_ordinal = {
        q.ordinal: q.id
        for q in session.scalars(
            select(m.FollowupQuestion).where(m.FollowupQuestion.assignment_version_id == av.id)
        )
    }
    existing = role_assignment_for(session, cfg)
    if existing is not None:
        session.delete(existing)  # safe: a draft config has no invitations
        session.flush()
    ra = m.RoleAssignment(
        role_config_version_id=cfg.id,
        assignment_version_id=av.id,
        rubric_version_id=rv.id,
        followup_ids=[by_ordinal[o] for o in ordinals],
        selection_rationale=option["rationale"],
    )
    session.add(ra)
    session.flush()
    audit.record(
        session,
        action="role_assignment.selected",
        entity="role_assignment",
        entity_id=ra.id,
        org_id=role.org_id,
        actor_id=actor_id,
        data={"assignment": f"{code}@{version}", "config_version": cfg.version, "followups": ordinals},
    )
    return ra


# ---------------------------------------------------------------- invitations


def invite(
    session: Session,
    role: m.JobRole,
    *,
    display_name: str,
    email: str,
    settings: Settings,
    actor_id: uuid.UUID,
    now: datetime | None = None,
) -> tuple[m.Invitation, str]:
    """Create an invitation and return it with the raw link token (shown once, never stored)."""
    now = now or datetime.now(UTC)
    cfg = latest_config(session, role)
    ra = role_assignment_for(session, cfg) if cfg is not None else None
    if ra is None:
        raise Conflict("select an assignment before inviting candidates")
    if cfg.status == "draft":
        cfg.status, cfg.locked_at = "locked", now
        audit.record(
            session,
            action="role_config.locked",
            entity="role_config_version",
            entity_id=cfg.id,
            org_id=role.org_id,
            actor_id=actor_id,
            data={"version": cfg.version},
        )
    cand = m.Candidate(org_id=role.org_id, display_name=display_name, email=email)
    session.add(cand)
    session.flush()
    token = secrets.token_urlsafe(32)
    inv = m.Invitation(
        candidate_id=cand.id,
        role_assignment_id=ra.id,
        token_hash=hash_invite_token(token),
        expires_at=now + timedelta(days=settings.invite_ttl_days),
    )
    session.add(inv)
    session.flush()
    audit.record(
        session,
        action="invitation.created",
        entity="invitation",
        entity_id=inv.id,
        org_id=role.org_id,
        actor_id=actor_id,
        data={"config_version": cfg.version},
    )
    return inv, token


def list_invitations(session: Session, role: m.JobRole) -> list[dict]:
    """Workflow state only, in invitation order. Never sorted or filtered by score."""
    rows = session.execute(
        select(m.Invitation, m.Candidate, m.RoleConfigVersion.version, m.Assignment.code, m.AssignmentVersion)
        .join(m.Candidate, m.Invitation.candidate_id == m.Candidate.id)
        .join(m.RoleAssignment, m.Invitation.role_assignment_id == m.RoleAssignment.id)
        .join(m.RoleConfigVersion, m.RoleAssignment.role_config_version_id == m.RoleConfigVersion.id)
        .join(m.AssignmentVersion, m.RoleAssignment.assignment_version_id == m.AssignmentVersion.id)
        .join(m.Assignment, m.AssignmentVersion.assignment_id == m.Assignment.id)
        .where(m.RoleConfigVersion.job_role_id == role.id)
        .order_by(m.Invitation.created_at, m.Invitation.id)
    ).all()
    return [
        {
            "id": inv.id,
            "candidate_name": cand.display_name,
            "candidate_email": cand.email,
            "status": inv.status,
            "invited_at": inv.created_at,
            "expires_at": inv.expires_at,
            "config_version": cfg_version,
            "assignment": f"{code}@{av.version}",
        }
        for inv, cand, cfg_version, code, av in rows
    ]
