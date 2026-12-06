"""Write git-versioned content into immutable DB rows.

Idempotent: re-running with unchanged content is a no-op. If a published version's
content hash changed, sync fails — publish a new version instead of editing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from renewz_core import content as c
from renewz_core import models as m


class PublishedContentChanged(Exception):
    pass


@dataclass
class SyncReport:
    created: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)


def _framework_versions(root: Path) -> list[str]:
    return sorted(p.stem for p in (root / "framework").glob("*.yaml"))


def sync_content(session: Session, root: Path = c.CONTENT_ROOT) -> SyncReport:
    report = SyncReport()
    fw_rows: dict[str, m.FrameworkVersion] = {}
    for version in _framework_versions(root):
        fw = c.load_framework(version, root)
        sha = c.content_sha256(fw)
        row = session.scalar(select(m.FrameworkVersion).where(m.FrameworkVersion.version == version))
        label = f"framework@{version}"
        if row is None:
            row = m.FrameworkVersion(version=version, content=fw.model_dump(mode="json"), sha256=sha)
            session.add(row)
            report.created.append(label)
        elif row.sha256 != sha:
            raise PublishedContentChanged(f"{label} is published and its content changed")
        else:
            report.unchanged.append(label)
        fw_rows[version] = row
    session.flush()

    for a in c.load_assignments(root):
        sha = c.content_sha256(a)
        asg = session.scalar(select(m.Assignment).where(m.Assignment.code == a.code))
        if asg is None:
            asg = m.Assignment(code=a.code, role_key=a.role_key, title=a.title)
            session.add(asg)
            session.flush()
        av = session.scalar(
            select(m.AssignmentVersion).where(
                m.AssignmentVersion.assignment_id == asg.id, m.AssignmentVersion.version == a.version
            )
        )
        if av is not None:
            if av.sha256 != sha:
                raise PublishedContentChanged(f"{a.ref} is published and its content changed")
            report.unchanged.append(a.ref)
            continue
        av = m.AssignmentVersion(
            assignment_id=asg.id,
            version=a.version,
            framework_version_id=fw_rows[a.framework_version].id,
            time_box_minutes=a.time_box_minutes,
            primary_signals=list(a.primary_signals),
            brief_md=a.brief_md,
            verification=dict(a.verification),
            sha256=sha,
        )
        session.add(av)
        session.flush()
        session.add(
            m.RubricVersion(
                assignment_version_id=av.id,
                version=a.rubric_version,
                content={k: v.model_dump() for k, v in (a.readiness_rubric | a.rubric).items()},
            )
        )
        session.add_all(
            m.FollowupQuestion(assignment_version_id=av.id, ordinal=i, text=q)
            for i, q in enumerate(a.followups, start=1)
        )
        report.created.append(a.ref)
    session.flush()
    return report
