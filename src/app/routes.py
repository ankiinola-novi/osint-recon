"""HTTP routes: v1 synchronous lookups + async job pipeline, SSE, graph, raw archive."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import EventSourceResponse, PlainTextResponse, Response
from sqlmodel import Session, select

from .aggregator import aggregate_scored, build_phone_report
from .cache import CacheStore
from .config import Settings, get_settings
from .graph import export_graphml, export_mermaid, graph_payload
from .jobs import JobManager
from .models import (
    CacheClearResponse,
    EmailLookupRequest,
    FieldResult,
    Job,
    JobCreated,
    JobCreateRequest,
    PhoneLookupRequest,
    PhoneReport,
    ProviderError,
    ProviderInfo,
    ProvidersResponse,
)
from .phone_utils import format_variants, normalize_phone
from .providers.base_provider import ProviderContext
from .raw_store import RawStore
from .registry import discover_providers

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["lookup"])

_CACHE: CacheStore | None = None
_RAW: RawStore | None = None
_JOBS: JobManager | None = None


def init_cache(settings: Settings) -> CacheStore:
    """Initialize the process-wide cache store (called at app startup)."""
    global _CACHE
    _CACHE = CacheStore(settings)
    return _CACHE


def init_raw(settings: Settings) -> RawStore:
    global _RAW
    _RAW = RawStore(settings)
    return _RAW


def init_jobs(settings: Settings, cache: CacheStore, raw: RawStore) -> JobManager:
    global _JOBS
    _JOBS = JobManager(settings, cache, raw)
    _JOBS.start()
    return _JOBS


def get_cache(settings: Settings = Depends(get_settings)) -> CacheStore:
    if _CACHE is None:
        return init_cache(settings)
    return _CACHE


def get_raw(settings: Settings = Depends(get_settings)) -> RawStore:
    if _RAW is None:
        return init_raw(settings)
    return _RAW


def get_jobs(
    settings: Settings = Depends(get_settings),
    cache: CacheStore = Depends(get_cache),
    raw: RawStore = Depends(get_raw),
) -> JobManager:
    if _JOBS is None:
        return init_jobs(settings, cache, raw)
    return _JOBS


def _ttl_for(provider: Any, settings: Settings) -> float:
    if provider.ttl_days is not None:
        return float(provider.ttl_days)
    bucket = "experimental" if provider.experimental else provider.cost_class
    return float(settings.ttl_days.get(bucket, 7.0))


async def orchestrate(
    states: list[Any],
    ctx: ProviderContext,
    settings: Settings,
    cache: CacheStore,
    *,
    disabled: set[str],
    enabled: set[str],
    no_cache: bool,
) -> tuple[dict[str, Any], list[str], list[ProviderError]]:
    """Synchronous v1 orchestrator (offline-first, cache-aware, fatal-isolated)."""
    active = []
    for state in states:
        p = state.provider
        if p.name in disabled:
            continue
        if p.name in enabled:
            if p.requires_key and settings.key_for_env(p.key_env) is None:
                continue
            active.append(p)
        elif state.enabled and not p.network:
            active.append(p)
    all_results: list[FieldResult] = []
    sources: list[str] = []
    errors: list[ProviderError] = []
    async with AsyncExitStack() as stack:
        needs_http = any(p.network for p in active)
        client = (
            await stack.enter_async_context(httpx.AsyncClient(timeout=settings.http_timeout))
            if needs_http
            else None
        )
        ctx.http_client = client
        for provider in active:
            cached = None if no_cache else cache.get(provider.name, ctx.normalized_input)
            if cached is not None:
                all_results.extend(cached)
                sources.append(provider.name)
                continue
            provider.bind(ctx)
            try:
                fields = await asyncio.wait_for(
                    provider.run(ctx),
                    timeout=settings.timeout_for(getattr(provider, "timeout_kind", "default")),
                )
            except Exception as exc:  # noqa: BLE001 - individual fatal isolation
                errors.append(ProviderError(provider=provider.name, message=str(exc)))
                continue
            if fields:
                cache.set(provider.name, ctx.normalized_input, fields, _ttl_for(provider, settings))
            all_results.extend(fields)
            sources.append(provider.name)
    return aggregate_scored(all_results, settings), sources, errors


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/providers", response_model=ProvidersResponse)
async def list_providers(settings: Settings = Depends(get_settings)) -> ProvidersResponse:
    infos = [
        ProviderInfo(
            name=s.provider.name,
            kind=s.provider.kind,
            tier=s.provider.tier,
            cost_class=s.provider.cost_class,
            reliability=s.provider.reliability,
            cost_units=s.provider.cost_units,
            requires_key=s.provider.requires_key,
            experimental=s.provider.experimental,
            scrape=s.provider.scrape,
            weight=s.provider.weight,
            declared_fields=sorted(s.provider.declared_fields),
            enabled=s.enabled,
            reason=s.reason,
        )
        for s in discover_providers(settings)
    ]
    return ProvidersResponse(
        providers=infos,
        tiers={k: v.enabled for k, v in settings.tiers.items()},
        budget=settings.budget.max_cost_units_per_run,
    )


@router.post("/cache/clear", response_model=CacheClearResponse)
async def clear_cache(cache: CacheStore = Depends(get_cache)) -> CacheClearResponse:
    return CacheClearResponse(cleared=cache.clear())


@router.post("/raw/prune")
async def prune_raw(
    retention_days: int | None = Query(default=None),
    raw: RawStore = Depends(get_raw),
) -> dict[str, int]:
    return {"pruned": raw.prune(retention_days)}


@router.post("/phone", response_model=PhoneReport)
async def phone_lookup(
    req: PhoneLookupRequest,
    no_cache: bool = Query(default=False, alias="no-cache"),
    disable: list[str] = Query(default_factory=list),
    settings: Settings = Depends(get_settings),
    cache: CacheStore = Depends(get_cache),
) -> PhoneReport:
    """Fast offline-only phone lookup (v1 compatibility; deep recon uses /api/jobs)."""
    try:
        e164, parsed = normalize_phone(req.number)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    ctx = ProviderContext(
        normalized_input=e164,
        e164=e164,
        parsed_phone=parsed,
        formats=format_variants(e164, parsed),
        config=settings,
    )
    entries, sources, errors = await orchestrate(
        discover_providers(settings),
        ctx,
        settings,
        cache,
        disabled=set(disable) | set(req.disabled_providers),
        enabled=set(req.enabled_providers),
        no_cache=no_cache,
    )
    flat = [f for entry in entries.values() for f in entry.candidates]
    return build_phone_report(e164, flat, sources, errors, settings)


@router.post("/email")
async def email_lookup(req: EmailLookupRequest) -> None:
    """Synchronous email lookups are replaced by the async job pipeline (POST /api/jobs)."""
    raise HTTPException(status_code=410, detail="Use POST /api/jobs with subject_type=email")


# ---------------------------------------------------------------------------
# Async job pipeline (section 0)
# ---------------------------------------------------------------------------


@router.post("/jobs", status_code=202, response_model=JobCreated)
async def create_job(
    req: JobCreateRequest,
    jobs: JobManager = Depends(get_jobs),
) -> JobCreated:
    """Submit a deep-recon job; returns immediately with 202 and {job_id}."""
    try:
        job = jobs.create_job(req)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return JobCreated(job_id=job.id, status=job.status)


@router.post("/jobs/dry-run")
async def dry_run(
    req: JobCreateRequest,
    jobs: JobManager = Depends(get_jobs),
) -> dict[str, Any]:
    """Print the provider plan and estimated cost without executing."""
    try:
        return jobs.plan(req)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    with Session(jobs.cache.engine) as session:
        job = session.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return job.model_dump()


@router.delete("/jobs/{job_id}")
async def cancel_job(job_id: str, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    ok = await jobs.cancel(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Job not found or already finished")
    return {"job_id": job_id, "status": "cancelled"}


@router.post("/jobs/{job_id}/resume")
async def resume_job(job_id: str, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    ok = await jobs.resume(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Stale job not found")
    return {"job_id": job_id, "status": "queued"}


@router.get("/jobs/{job_id}/report")
async def job_report(job_id: str, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    summary = jobs.load_summary(job_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="Report not ready")
    return summary


@router.get("/jobs/{job_id}/explain")
async def explain_job(job_id: str, jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    """Full evidence ledger: every field, candidate, provider, and score contribution."""
    summary = jobs.load_summary(job_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="Report not ready")
    report = summary["report"]
    return {
        "job_id": job_id,
        "subject": report.get("e164") or report.get("email"),
        "fields": report.get("fields", []),
        "evidence": report.get("evidence", []),
        "sources": report.get("sources", []),
        "errors": report.get("errors", []),
        "cost_units": summary.get("cost_units"),
        "snapshot_hash": summary.get("snapshot_hash"),
    }


@router.get("/jobs/{job_id}/stream")
async def stream_job(
    job_id: str,
    request: Request,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    jobs: JobManager = Depends(get_jobs),
) -> EventSourceResponse:
    """SSE stream with Last-Event-ID replay reconstructed from provider_call rows."""
    try:
        after = int(last_event_id) if last_event_id else 0
    except ValueError:
        after = 0

    queue = jobs.subscribe(job_id)
    # Subscribe before snapshotting history so no event is lost in the gap.
    # Prefer exact in-process live events for reconnect; reconstruct from provider_call
    # rows after a restart or when the live buffer was evicted.
    live = jobs.live_events(job_id)
    persisted = live if len(live) >= after else jobs.events_from_db(job_id)
    if not persisted and jobs.load_summary(job_id) is None:
        with Session(jobs.cache.engine) as session:
            if session.get(Job, job_id) is None:
                jobs.unsubscribe(job_id, queue)
                raise HTTPException(status_code=404, detail="Job not found")

    def sse(ev: Any) -> str:
        data = json.dumps(ev.data, default=str)
        return f"id: {ev.id}\nevent: {ev.event}\ndata: {data}\n\n"

    async def generator() -> AsyncIterator[str]:
        seen = after
        try:
            for ev in persisted:
                if ev.id > seen:
                    seen = ev.id
                    yield sse(ev)
            if any(ev.event == "job.done" for ev in persisted):
                return
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    yield "event: ping\ndata: {}\n\n"
                    continue
                if ev.id > seen:
                    seen = ev.id
                    yield sse(ev)
                if ev.event == "job.done":
                    break
        finally:
            jobs.unsubscribe(job_id, queue)

    return EventSourceResponse(generator())


@router.post("/jobs/{job_id}/expand")
async def expand_job(
    job_id: str,
    jobs: JobManager = Depends(get_jobs),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Enqueue depth+1 jobs from high-confidence graph nodes (max depth 2, max 10 children)."""
    from .graph import expansion_candidates

    summary = jobs.load_summary(job_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="Job not ready")
    visited: set[str] = set()
    with Session(jobs.cache.engine) as session:
        parent = session.get(Job, job_id)
        if parent is None:
            raise HTTPException(status_code=404, detail="Job not found")
        depth = parent.depth
        # Walk the ancestor chain and previously enqueued children so expansion never cycles.
        cursor: Job | None = parent
        seen_jobs: set[str] = set()
        while cursor is not None and cursor.id not in seen_jobs:
            seen_jobs.add(cursor.id)
            visited.add(cursor.subject_value)
            children = session.exec(select(Job).where(Job.parent_job_id == cursor.id)).all()
            visited.update(child.subject_value for child in children)
            cursor = session.get(Job, cursor.parent_job_id) if cursor.parent_job_id else None
    if depth >= settings.expansion.max_depth:
        return {"enqueued": [], "reason": "max_depth_reached"}
    candidates = expansion_candidates(
        jobs.cache.engine,
        min_confidence=settings.expansion.min_confidence,
        visited=visited,
        limit=settings.expansion.max_children,
    )
    enqueued: list[str] = []
    for node_type, value in candidates:
        req = JobCreateRequest(
            subject_type="phone" if node_type == "phone" else "email",
            subject_value=value,
            depth=depth + 1,
            parent_job_id=job_id,
        )
        try:
            child = jobs.create_job(req)
            enqueued.append(child.id)
        except ValueError:
            continue
    return {"enqueued": enqueued, "depth": depth + 1}


@router.get("/graph")
async def get_graph(jobs: JobManager = Depends(get_jobs)) -> dict[str, Any]:
    return graph_payload(jobs.cache.engine)


@router.get("/graph/graphml")
async def get_graphml(jobs: JobManager = Depends(get_jobs)) -> PlainTextResponse:
    return PlainTextResponse(export_graphml(jobs.cache.engine), media_type="application/xml")


@router.get("/graph/mermaid")
async def get_mermaid(jobs: JobManager = Depends(get_jobs)) -> PlainTextResponse:
    return PlainTextResponse(export_mermaid(jobs.cache.engine), media_type="text/plain")


@router.get("/raw/{sha}")
async def get_raw_artifact(sha: str, raw: RawStore = Depends(get_raw)) -> Response:
    body = raw.read_bytes(sha)
    if body is None:
        raise HTTPException(status_code=404, detail="Artifact not found")
    sidecar = raw.read_sidecar(sha) or {}
    return Response(
        content=body,
        media_type=sidecar.get("content_type", "application/octet-stream"),
        headers={"X-Raw-SHA256": sha, "X-Raw-Status": str(sidecar.get("status", ""))},
    )


@router.get("/raw/{sha}/sidecar")
async def get_raw_sidecar(sha: str, raw: RawStore = Depends(get_raw)) -> dict[str, Any]:
    sidecar = raw.read_sidecar(sha)
    if sidecar is None:
        raise HTTPException(status_code=404, detail="Artifact sidecar not found")
    return sidecar
