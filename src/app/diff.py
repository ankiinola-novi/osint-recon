"""Run-to-run diff engine: emits added/removed/changed findings."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from .models import Change, Run, Subject

TRACKED_FIELDS = (
    "whatsapp_photo_hash",
    "whatsapp_about",
    "telegram_bio",
    "carrier_offline",
    "carrier",
    "mx",
    "tenant",
    "tenant_org_name",
    "breach_hits",
    "account_hits",
    "name_candidates",
)


def _latest_run(engine: Engine, subject_value: str) -> Run | None:
    with Session(engine) as session:
        subject = session.exec(
            select(Subject).where(Subject.canonical_value == subject_value)
        ).first()
        if subject is None:
            return None
        return session.exec(
            select(Run).where(Run.subject_id == subject.id).order_by(col(Run.created_at).desc())
        ).first()


def compute_diff(
    engine: Engine,
    subject_value: str,
    current_fields: dict[str, Any],
    *,
    save: bool = False,
) -> list[Change]:
    """Compare current field values against the previous run for the same subject."""
    previous = _latest_run(engine, subject_value)
    if previous is None:
        return []
    before = json.loads(previous.fields_json or "{}")
    changes: list[Change] = []
    for key in TRACKED_FIELDS:
        old = before.get(key)
        new = current_fields.get(key)
        if key in ("breach_hits", "name_candidates"):
            old_n = len(old or [])
            new_n = len(new or [])
            if old_n != new_n:
                changes.append(
                    Change(
                        field=key,
                        before=old_n,
                        after=new_n,
                        direction="added" if new_n > old_n else "removed",
                    )
                )
            continue
        if key == "account_hits" and isinstance(old, dict) and isinstance(new, dict):
            for site in sorted(set(new) - set(old)):
                changes.append(
                    Change(
                        field=f"account_hits.{site}",
                        before=None,
                        after=new[site],
                        direction="added",
                    )
                )
            for site in sorted(set(old) - set(new)):
                changes.append(
                    Change(
                        field=f"account_hits.{site}",
                        before=old[site],
                        after=None,
                        direction="removed",
                    )
                )
            continue
        if old != new:
            change_dir: Literal["added", "removed", "changed"] = (
                "added"
                if old in (None, "", [], {})
                else "removed"
                if new in (None, "", [], {})
                else "changed"
            )
            changes.append(Change(field=key, before=old, after=new, direction=change_dir))
    return changes


def changed_since(engine: Engine, subject_value: str) -> str | None:
    """Return the ISO-8601 timestamp of the previous run for a subject."""
    previous = _latest_run(engine, subject_value)
    if previous is None:
        return None
    return datetime.fromtimestamp(previous.created_at, UTC).isoformat()


def save_run(
    engine: Engine,
    subject_value: str,
    job_id: str,
    snapshot_hash: str,
    fields: dict[str, Any],
) -> str:
    """Persist a completed run snapshot for future diffs."""
    with Session(engine) as session:
        subject = session.exec(
            select(Subject).where(Subject.canonical_value == subject_value)
        ).first()
        if subject is None:
            subject = Subject(canonical_value=subject_value, type="unknown")
            session.add(subject)
            session.flush()
        run = Run(
            subject_id=subject.id,
            job_id=job_id,
            snapshot_hash=snapshot_hash,
            fields_json=json.dumps(fields, default=str),
        )
        session.add(run)
        session.commit()
        return run.id
