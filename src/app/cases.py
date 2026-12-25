"""Case management persistence helpers and self-contained ZIP case bundles."""

from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile
from typing import Any

from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from .exports import TOOL_VERSION
from .graph import export_graphml
from .models import (
    Case,
    CaseSubject,
    Note,
    Run,
    Schedule,
    Subject,
    SubjectTag,
    Tag,
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def get_or_create_subject(session: Session, subject_type: str, value: str) -> Subject:
    row = session.exec(
        select(Subject).where(
            Subject.type == subject_type, Subject.canonical_value == value
        )
    ).first()
    if row is None:
        row = Subject(type=subject_type, canonical_value=value)
        session.add(row)
        session.flush()
    return row


def create_case(engine: Engine, name: str, description: str = "") -> Case:
    with Session(engine) as session:
        case = Case(name=name, description=description)
        session.add(case)
        session.commit()
        session.refresh(case)
        return case


def list_cases(engine: Engine, tag: str | None = None) -> list[dict[str, Any]]:
    with Session(engine) as session:
        cases = session.exec(select(Case).order_by(col(Case.created_at).desc())).all()
        out: list[dict[str, Any]] = []
        for case in cases:
            links = session.exec(
                select(CaseSubject).where(CaseSubject.case_id == case.id)
            ).all()
            subjects = [
                s
                for link in links
                if (s := session.get(Subject, link.subject_id)) is not None
            ]
            if tag and not any(
                (t := session.get(Tag, st.tag_id)) is not None and t.name == tag
                for s in subjects
                for st in session.exec(
                    select(SubjectTag).where(SubjectTag.subject_id == s.id)
                ).all()
            ):
                continue
            last_run = max((s.last_seen for s in subjects), default=None)
            changed = any(
                session.exec(
                    select(Run).where(Run.subject_id == s.id)
                ).first()
                is not None
                and _changed_between_runs(session, s.id)
                for s in subjects
            )
            tags = sorted(
                {
                    t.name
                    for s in subjects
                    for st in session.exec(
                        select(SubjectTag).where(SubjectTag.subject_id == s.id)
                    ).all()
                    if (t := session.get(Tag, st.tag_id)) is not None
                }
            )
            out.append(
                {
                    **case.model_dump(),
                    "subject_count": len(subjects),
                    "subjects": [
                        {"id": s.id, "type": s.type, "value": s.canonical_value,
                         "watchlist": s.watchlist, "pinned": s.pinned}
                        for s in subjects
                    ],
                    "last_run": last_run,
                    "changed_since_last_run": changed,
                    "tags": tags,
                }
            )
        return out


def _changed_between_runs(session: Session, subject_id: str) -> bool:
    runs = session.exec(
        select(Run).where(Run.subject_id == subject_id).order_by(col(Run.created_at).desc())
    ).all()
    if len(runs) < 2:
        return False
    return runs[0].snapshot_hash != runs[1].snapshot_hash


def add_subject_to_case(
    engine: Engine, case_id: str, subject_type: str, value: str, role: str = "subject"
) -> CaseSubject | None:
    with Session(engine) as session:
        if session.get(Case, case_id) is None:
            return None
        subject = get_or_create_subject(session, subject_type, value)
        existing = session.exec(
            select(CaseSubject).where(
                CaseSubject.case_id == case_id, CaseSubject.subject_id == subject.id
            )
        ).first()
        if existing is None:
            existing = CaseSubject(case_id=case_id, subject_id=subject.id, role=role)
            session.add(existing)
            session.commit()
            session.refresh(existing)
        return existing


def add_note(
    engine: Engine, case_id: str, body: str, subject_id: str | None = None
) -> Note | None:
    with Session(engine) as session:
        if session.get(Case, case_id) is None:
            return None
        note = Note(case_id=case_id, subject_id=subject_id, body=body)
        session.add(note)
        session.commit()
        session.refresh(note)
        return note


def assign_tag(engine: Engine, subject_id: str, name: str, color: str = "#38bdf8") -> bool:
    with Session(engine) as session:
        if session.get(Subject, subject_id) is None:
            return False
        tag = session.exec(select(Tag).where(Tag.name == name)).first()
        if tag is None:
            tag = Tag(name=name, color=color)
            session.add(tag)
            session.flush()
        link = session.exec(
            select(SubjectTag).where(
                SubjectTag.subject_id == subject_id, SubjectTag.tag_id == tag.id
            )
        ).first()
        if link is None:
            session.add(SubjectTag(subject_id=subject_id, tag_id=tag.id))
            session.commit()
        return True


def build_case_bundle(engine: Engine, case_id: str, raw_store: Any) -> bytes | None:
    """Stream a self-contained ZIP with reports, raw artifacts, notes, graph, and manifest."""
    with Session(engine) as session:
        case = session.get(Case, case_id)
        if case is None:
            return None
        links = session.exec(select(CaseSubject).where(CaseSubject.case_id == case_id)).all()
        subjects = [
            s for link in links if (s := session.get(Subject, link.subject_id)) is not None
        ]
        notes = session.exec(select(Note).where(Note.case_id == case_id)).all()
        runs = [
            r
            for s in subjects
            for r in session.exec(select(Run).where(Run.subject_id == s.id)).all()
        ]

    buf = io.BytesIO()
    entries: list[dict[str, Any]] = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        notes_md = "\n\n---\n\n".join(
            f"## Note {n.id} ({n.created_at})\n\n{n.body}" for n in notes
        ) or "# Notes\n\nNo notes.\n"
        notes_bytes = notes_md.encode("utf-8")
        zf.writestr("notes.md", notes_bytes)
        entries.append({"path": "notes.md", "sha256": _sha(notes_bytes), "bytes": len(notes_bytes)})

        graphml = export_graphml(engine).encode("utf-8")
        zf.writestr("graph.graphml", graphml)
        entries.append({"path": "graph.graphml", "sha256": _sha(graphml), "bytes": len(graphml)})

        seen_artifacts: set[str] = set()
        for run in runs:
            report = json.loads(run.fields_json or "{}")
            payload = json.dumps(
                {
                    "run_id": run.job_id,
                    "subject": next(
                        (s.canonical_value for s in subjects if s.id == run.subject_id), ""
                    ),
                    "snapshot_hash": run.snapshot_hash,
                    "created_at": run.created_at,
                    "fields": report,
                },
                indent=2,
                default=str,
            ).encode("utf-8")
            path = f"reports/{run.job_id}.json"
            zf.writestr(path, payload)
            entries.append({"path": path, "sha256": _sha(payload), "bytes": len(payload)})

            # Include raw artifacts referenced by provider calls of this job.
            from .models import ProviderCall

            with Session(engine) as session:
                calls = session.exec(
                    select(ProviderCall).where(ProviderCall.job_id == run.job_id)
                ).all()
            for call in calls:
                sha = call.raw_sha256
                if not sha or sha in seen_artifacts:
                    continue
                body = raw_store.read_bytes(sha) if raw_store is not None else None
                if body is None:
                    continue
                seen_artifacts.add(sha)
                raw_path = f"raw/{sha}.bin"
                zf.writestr(raw_path, body)
                entries.append(
                    {"path": raw_path, "sha256": _sha(body), "bytes": len(body)}
                )
                sidecar = raw_store.read_sidecar(sha) if raw_store is not None else None
                if sidecar:
                    side_bytes = json.dumps(sidecar, indent=2, default=str).encode()
                    side_path = f"raw/{sha}.json"
                    zf.writestr(side_path, side_bytes)
                    entries.append(
                        {"path": side_path, "sha256": _sha(side_bytes), "bytes": len(side_bytes)}
                    )

        manifest = {
            "case_id": case.id,
            "case_name": case.name,
            "tool_version": TOOL_VERSION,
            "created_at": time.time(),
            "subjects": [s.canonical_value for s in subjects],
            "entry_count": len(entries),
            "entries": entries,
        }
        manifest_bytes = json.dumps(manifest, indent=2).encode()
        zf.writestr("manifest.json", manifest_bytes)
    return buf.getvalue()


def subject_summary(engine: Engine, subject_id: str) -> dict[str, Any] | None:
    with Session(engine) as session:
        subject = session.get(Subject, subject_id)
        if subject is None:
            return None
        runs = session.exec(
            select(Run).where(Run.subject_id == subject_id).order_by(col(Run.created_at).desc())
        ).all()
        schedules = session.exec(
            select(Schedule).where(Schedule.subject_id == subject_id)
        ).all()
        return {
            **subject.model_dump(),
            "run_count": len(runs),
            "last_run": runs[0].created_at if runs else None,
            "schedules": [s.model_dump() for s in schedules],
        }
