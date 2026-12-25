"""Batch A API routes: exports, presets, cases, notes, tags, watchlist, schedules."""

from __future__ import annotations

import hashlib
import logging
import secrets
import time
from datetime import UTC, datetime
from typing import Any

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func
from sqlmodel import Session, select

from .backup import BackupError, create_backup, restore_backup
from .cases import (
    add_note,
    add_subject_to_case,
    assign_tag,
    build_case_bundle,
    create_case,
    list_cases,
    subject_summary,
)
from .config import Settings, get_settings
from .exports import build_export
from .jobs import JobManager
from .models import CacheEntry, Case, CaseSubject, Job, Note
from .raw_store import RawStore
from .routes import get_jobs, get_raw
from .scheduler import add_schedule

logger = logging.getLogger(__name__)
router = APIRouter(tags=["workflow"])


class PresetRequest(BaseModel):
    name: str
    tiers: list[str] = Field(default_factory=list)
    disabled_providers: list[str] = Field(default_factory=list)
    enabled_providers: list[str] = Field(default_factory=list)


class CaseCreate(BaseModel):
    name: str
    description: str = ""


class CaseUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    closed_at: float | None = None


class CaseSubjectRequest(BaseModel):
    subject_type: str
    subject_value: str
    role: str = "subject"


class NoteCreate(BaseModel):
    body: str
    subject_id: str | None = None


class TagCreate(BaseModel):
    name: str
    color: str = "#38bdf8"


class SubjectTagRequest(BaseModel):
    name: str
    color: str = "#38bdf8"


class SubjectUpdate(BaseModel):
    watchlist: bool | None = None
    pinned: bool | None = None


class ScheduleCreate(BaseModel):
    subject_type: str
    subject_value: str
    every: str = "24h"
    notifier: str = "ntfy"
    target: str = ""


class NotificationTestRequest(BaseModel):
    subject: str
    notifier: str | None = None
    target: str | None = None


INTERVAL_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_interval(value: str) -> int:
    text = value.strip().lower()
    if text.isdigit():
        return int(text)
    for suffix, mult in INTERVAL_UNITS.items():
        if text.endswith(suffix) and text[:-1].isdigit():
            return int(text[:-1]) * mult
    raise ValueError(f"Invalid interval: {value} (use e.g. 24h, 30m, 3600)")


def save_preset_to_config(name: str, preset: dict[str, Any]) -> None:
    """Update only the `presets:` block in config.yaml, preserving other comments."""
    from .config import PROJECT_ROOT

    cfg_path = PROJECT_ROOT / "config.yaml"
    text = cfg_path.read_text(encoding="utf-8")
    existing = yaml.safe_load(text) or {}
    presets = dict(existing.get("presets") or {})
    presets[name] = preset
    dumped = yaml.safe_dump({"presets": presets}, sort_keys=False).rstrip()
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("presets:")), None)
    if start is None:
        cfg_path.write_text(text.rstrip() + "\n\n" + dumped + "\n", encoding="utf-8")
    else:
        end = start + 1
        while end < len(lines) and (lines[end].startswith("  ") or not lines[end].strip()):
            end += 1
        lines[start:end] = dumped.splitlines()
        cfg_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    get_settings.cache_clear()


@router.get("/api/config/presets")
def get_presets(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return {name: preset.model_dump() for name, preset in settings.presets.items()}


@router.post("/api/config/presets")
def put_preset(req: PresetRequest) -> dict[str, Any]:
    if not req.name or not req.name.replace("_", "").isalnum():
        raise HTTPException(status_code=422, detail="Preset name must be alphanumeric")
    payload = {
        "tiers": req.tiers,
        "disabled_providers": req.disabled_providers,
        "enabled_providers": req.enabled_providers,
    }
    save_preset_to_config(req.name, payload)
    return {"name": req.name, **payload}


@router.post("/api/token/rotate")
def rotate_token(settings: Settings = Depends(get_settings)) -> dict[str, str]:
    """Rotate the bearer token; returns the plaintext token exactly once.

    Only the SHA-256 hash is persisted. When auth is enabled and a token
    already exists, the bearer middleware requires the current token first.
    """
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    path = settings.resolve_path(settings.auth_token_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(digest + "\n", encoding="utf-8")
    path.chmod(0o600)
    return {"token": token, "token_sha256": digest}


@router.get("/api/backup")
def download_backup(settings: Settings = Depends(get_settings)) -> Response:
    """Return an age-encrypted tar backup of DB, raw store, jobs, and audit log."""
    try:
        payload = create_backup(settings)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return Response(
        content=payload,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="osint-backup-{stamp}.age"'},
    )


@router.post("/api/restore")
async def restore_backup_endpoint(
    file: UploadFile,
    force: bool = Query(False, alias="force"),
    jobs: JobManager = Depends(get_jobs),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Replace the local store with an age-encrypted backup (force=true)."""
    if not force:
        raise HTTPException(
            status_code=409,
            detail="Restore overwrites local data; pass force=true to confirm",
        )
    payload = await file.read()
    try:
        return await restore_backup(settings, payload, jobs)
    except BackupError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/api/prune")
def prune_data(
    commit: bool = Query(False, alias="commit"),
    days: int | None = Query(None),
    jobs: JobManager = Depends(get_jobs),
) -> dict[str, Any]:
    """Prune expired raw artifacts and cache entries (dry-run unless commit=true)."""
    retention = days if days is not None else jobs.settings.raw_retention_days
    cutoff = time.time() - retention * 86400
    raw_total = 0
    raw_expired = 0
    for sidecar in jobs.raw_store.root.glob("*/*.json"):
        raw_total += 1
        meta = jobs.raw_store.read_sidecar(sidecar.stem) or {}
        saved_at = meta.get("saved_at")
        try:
            timestamp = (
                datetime.fromisoformat(str(saved_at)).timestamp()
                if saved_at
                else sidecar.stat().st_mtime
            )
        except ValueError:
            timestamp = sidecar.stat().st_mtime
        if timestamp < cutoff:
            raw_expired += 1
    with Session(jobs.cache.engine) as session:
        cache_total = int(session.exec(select(func.count()).select_from(CacheEntry)).one())
        cache_expired = int(
            session.exec(
                select(func.count())
                .select_from(CacheEntry)
                .where(CacheEntry.expires_at <= time.time())
            ).one()
        )
    if not commit:
        return {
            "dry_run": True,
            "retention_days": retention,
            "raw_artifacts": raw_total,
            "raw_expired": raw_expired,
            "cache_entries": cache_total,
            "cache_expired": cache_expired,
        }
    return {
        "ok": True,
        "raw_removed": jobs.raw_store.prune(retention),
        "cache_removed": jobs.cache.prune_expired(),
    }


@router.get("/api/jobs/{job_id}/export")
def export_job(
    job_id: str,
    fmt: str = Query(default="json", alias="format"),
    jobs: JobManager = Depends(get_jobs),
) -> Response:
    summary = jobs.load_summary(job_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="Report not ready")
    with Session(jobs.cache.engine) as session:
        from .models import Job

        job = session.get(Job, job_id)
        subject = job.subject_value if job else ""
    try:
        content, media_type, filename = build_export(
            fmt, jobs.cache.engine, summary, job_id, subject
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/cases")
def get_cases(tag: str | None = None, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    return {"cases": list_cases(jobs.cache.engine, tag=tag)}


@router.post("/api/cases", status_code=201)
def post_case(req: CaseCreate, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    case = create_case(jobs.cache.engine, req.name, req.description)
    return case.model_dump()


@router.get("/api/cases/{case_id}")
def get_case(case_id: str, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    cases = list_cases(jobs.cache.engine)
    match = next((c for c in cases if c["id"] == case_id), None)
    if match is None:
        raise HTTPException(status_code=404, detail="Case not found")
    with Session(jobs.cache.engine) as session:
        match["notes"] = [
            n.model_dump() for n in session.exec(select(Note).where(Note.case_id == case_id)).all()
        ]
    return match


@router.patch("/api/cases/{case_id}")
def patch_case(
    case_id: str, req: CaseUpdate, jobs: JobManager = Depends(get_jobs)
) -> dict[str, Any]:
    with Session(jobs.cache.engine) as session:
        case = session.get(Case, case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Case not found")
        for key in ("name", "description", "closed_at"):
            value = getattr(req, key)
            if value is not None:
                setattr(case, key, value)
        session.commit()
        session.refresh(case)
        return case.model_dump()


@router.delete("/api/cases/{case_id}")
def delete_case(case_id: str, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    with Session(jobs.cache.engine) as session:
        if session.get(Case, case_id) is None:
            raise HTTPException(status_code=404, detail="Case not found")
        session.exec(delete(Note).where(Note.case_id == case_id))  # type: ignore[arg-type]
        session.exec(delete(CaseSubject).where(CaseSubject.case_id == case_id))  # type: ignore[arg-type]
        session.delete(session.get(Case, case_id))
        session.commit()
    return {"deleted": case_id}


@router.post("/api/cases/{case_id}/subjects", status_code=201)
def post_case_subject(
    case_id: str, req: CaseSubjectRequest, jobs: JobManager = Depends(get_jobs)
) -> dict[str, Any]:
    link = add_subject_to_case(
        jobs.cache.engine, case_id, req.subject_type, req.subject_value, req.role
    )
    if link is None:
        raise HTTPException(status_code=404, detail="Case not found")
    return link.model_dump()


@router.delete("/api/cases/{case_id}/subjects/{subject_id}")
def delete_case_subject(
    case_id: str, subject_id: str, jobs: JobManager = Depends(get_jobs)
) -> dict[str, Any]:
    with Session(jobs.cache.engine) as session:
        link = session.exec(
            select(CaseSubject).where(
                CaseSubject.case_id == case_id, CaseSubject.subject_id == subject_id
            )
        ).first()
        if link is None:
            raise HTTPException(status_code=404, detail="Membership not found")
        session.delete(link)
        session.commit()
    return {"deleted": subject_id}


@router.get("/api/cases/{case_id}/notes")
def get_case_notes(case_id: str, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    with Session(jobs.cache.engine) as session:
        return {
            "notes": [
                n.model_dump()
                for n in session.exec(select(Note).where(Note.case_id == case_id)).all()
            ]
        }


@router.post("/api/cases/{case_id}/notes", status_code=201)
def post_case_note(
    case_id: str, req: NoteCreate, jobs: JobManager = Depends(get_jobs)
) -> dict[str, Any]:
    note = add_note(jobs.cache.engine, case_id, req.body, req.subject_id)
    if note is None:
        raise HTTPException(status_code=404, detail="Case not found")
    return note.model_dump()


@router.delete("/api/cases/{case_id}/notes/{note_id}")
def delete_case_note(
    case_id: str, note_id: str, jobs: JobManager = Depends(get_jobs)
) -> dict[str, Any]:
    with Session(jobs.cache.engine) as session:
        note = session.get(Note, note_id)
        if note is None or note.case_id != case_id:
            raise HTTPException(status_code=404, detail="Note not found")
        session.delete(note)
        session.commit()
    return {"deleted": note_id}


@router.get("/api/cases/{case_id}/bundle")
def download_case_bundle(
    case_id: str,
    jobs: JobManager = Depends(get_jobs),
    raw: RawStore = Depends(get_raw),
) -> Response:
    data = build_case_bundle(jobs.cache.engine, case_id, raw)
    if data is None:
        raise HTTPException(status_code=404, detail="Case not found")
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="case-{case_id}.zip"'},
    )


@router.get("/api/tags")
def get_tags(jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    from .models import Tag

    with Session(jobs.cache.engine) as session:
        return {"tags": [t.model_dump() for t in session.exec(select(Tag)).all()]}


@router.post("/api/tags", status_code=201)
def post_tag(req: TagCreate, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    from .models import Tag

    with Session(jobs.cache.engine) as session:
        tag = session.exec(select(Tag).where(Tag.name == req.name)).first()
        if tag is None:
            tag = Tag(name=req.name, color=req.color)
            session.add(tag)
            session.commit()
            session.refresh(tag)
        return tag.model_dump()


@router.post("/api/subjects/{subject_id}/tags")
def post_subject_tag(
    subject_id: str, req: SubjectTagRequest, jobs: JobManager = Depends(get_jobs)
) -> dict[str, Any]:
    if not assign_tag(jobs.cache.engine, subject_id, req.name, req.color):
        raise HTTPException(status_code=404, detail="Subject not found")
    return {"subject_id": subject_id, "tag": req.name}


@router.patch("/api/subjects/{subject_id}")
def patch_subject(
    subject_id: str, req: SubjectUpdate, jobs: JobManager = Depends(get_jobs)
) -> dict[str, Any]:
    from .models import Subject

    with Session(jobs.cache.engine) as session:
        subject = session.get(Subject, subject_id)
        if subject is None:
            raise HTTPException(status_code=404, detail="Subject not found")
        if req.watchlist is not None:
            subject.watchlist = req.watchlist
        if req.pinned is not None:
            subject.pinned = req.pinned
        session.commit()
        session.refresh(subject)
        return subject.model_dump()


@router.get("/api/subjects/{subject_id}")
def get_subject(subject_id: str, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    data = subject_summary(jobs.cache.engine, subject_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Subject not found")
    return data


@router.get("/api/schedules")
def get_schedules(jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    from .models import Schedule

    with Session(jobs.cache.engine) as session:
        return {"schedules": [s.model_dump() for s in session.exec(select(Schedule)).all()]}


@router.post("/api/schedules", status_code=201)
def post_schedule(req: ScheduleCreate, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    try:
        seconds = parse_interval(req.every)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    row = add_schedule(
        jobs.cache.engine, req.subject_type, req.subject_value, seconds, req.notifier, req.target
    )
    return row.model_dump()


@router.delete("/api/schedules/{schedule_id}")
def delete_schedule(schedule_id: str, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    from .models import Schedule

    with Session(jobs.cache.engine) as session:
        row = session.get(Schedule, schedule_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Schedule not found")
        session.delete(row)
        session.commit()
    return {"deleted": schedule_id}


@router.post("/api/replay/artifact/{sha}")
def replay_single_artifact(sha: str, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    """Re-parse one archived artifact from disk with zero network calls."""
    from .models import ProviderCall
    from .providers.base_provider import ProviderContext
    from .registry import discover_providers

    with Session(jobs.cache.engine) as session:
        call = session.exec(select(ProviderCall).where(ProviderCall.raw_sha256 == sha)).first()
        job = session.get(Job, call.job_id) if call else None
    if call is None or job is None:
        raise HTTPException(status_code=404, detail="Artifact not found")
    provider = next(
        (s.provider for s in discover_providers(jobs.settings) if s.provider.name == call.provider),
        None,
    )
    if provider is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    import asyncio

    ctx = ProviderContext(
        normalized_input=job.subject_value,
        config=jobs.settings,
        raw_store=jobs.raw_store,
        job_id=job.id,
        artifact_sha256=sha,
        reveal_secrets=job.reveal_secrets,
    )
    if job.subject_type == "phone":
        from phonenumbers import parse as parse_phone

        from .phone_utils import format_variants, normalize_phone

        e164, parsed = normalize_phone("phone", job.subject_value)
        ctx.e164 = e164
        ctx.parsed_phone = parse_phone(e164, None)
        ctx.formats = format_variants(e164, ctx.parsed_phone)
    else:
        ctx.normalized_email = job.subject_value
        ctx.local_part, ctx.domain = job.subject_value.rsplit("@", 1)
    provider.bind(ctx)
    try:
        fields = asyncio.run(provider.parse_artifact(ctx, sha))
    except NotImplementedError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "provider": call.provider,
        "sha256": sha,
        "fields": [f.model_dump(mode="json") for f in fields],
    }


@router.post("/api/notifications/test")
async def post_notification_test(
    req: NotificationTestRequest, settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    from .notifications import format_notification, send_notification

    title, body = format_notification(
        req.subject,
        [{"field": "test", "before": None, "after": "ok", "direction": "added"}],
        f"{settings.scheduler_base_url}/api/jobs/test",
    )
    ok = await send_notification(
        req.notifier or "ntfy",
        req.target or "",
        settings.notifications,
        title=title,
        body=body,
    )
    return {"sent": ok, "title": title, "body": body}
