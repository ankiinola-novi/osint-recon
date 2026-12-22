"""Async job pipeline: 202 submission, worker pool, SSE events, cancellation, resume."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections import defaultdict
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from sqlmodel import Session, select

from .cache import CacheStore
from .config import Settings
from .http_client import proxy_for
from .models import (
    FieldResult,
    Job,
    JobCreateRequest,
    PlanEntry,
    ProviderCall,
    ProviderError,
    Subject,
)
from .phone_utils import format_variants, normalize_phone
from .providers.base_provider import BaseProvider, ProviderContext
from .raw_store import RawStore
from .registry import ProviderState, discover_providers

logger = logging.getLogger(__name__)
EMAIL_RE = re.compile(
    r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$"
)


@dataclass(frozen=True)
class StreamEvent:
    id: int
    event: str
    data: dict[str, Any]


def normalize_subject(subject_type: str, value: str) -> str:
    """Validate and canonicalize a phone number or email address."""
    if subject_type == "phone":
        e164, _ = normalize_phone(value)
        return e164
    normalized = value.strip().lower()
    if not EMAIL_RE.match(normalized):
        raise ValueError("Invalid email address syntax")
    return normalized


class JobManager:
    """Coordinates provider execution, raw archival, scoring, and live SSE events."""

    def __init__(self, settings: Settings, cache: CacheStore, raw_store: RawStore) -> None:
        self.settings = settings
        self.cache = cache
        self.raw_store = raw_store
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._workers: list[asyncio.Task[None]] = []
        self._job_tasks: dict[str, set[asyncio.Task[None]]] = defaultdict(set)
        self._provider_tasks: dict[str, dict[str, asyncio.Task[None]]] = defaultdict(dict)
        self._global_sem = asyncio.Semaphore(settings.concurrency.max_providers)
        self._provider_sems: dict[str, asyncio.Semaphore] = {}
        self._live: dict[str, list[StreamEvent]] = defaultdict(list)
        self._subscribers: dict[str, set[asyncio.Queue[StreamEvent]]] = defaultdict(set)
        self._next_id: dict[str, int] = defaultdict(int)
        self._summaries: dict[str, dict[str, Any]] = {}
        self._started = False

    @property
    def summaries_dir(self) -> Path:
        path = self.settings.resolve_path(self.settings.raw_dir).parent / "jobs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def start(self) -> None:
        """Start worker tasks and mark interrupted jobs stale."""
        if self._started:
            return
        self._started = True
        for _ in range(4):
            self._workers.append(asyncio.create_task(self._worker(), name="job-worker"))
        with Session(self.cache.engine) as session:
            interrupted = session.exec(
                select(Job).where(Job.status.in_(["queued", "running"]))
            ).all()
            for job in interrupted:
                job.status = "stale"
                job.error = "Interrupted by restart; re-queue via POST /api/jobs/{id}/resume"
                calls = session.exec(
                    select(ProviderCall).where(
                        ProviderCall.job_id == job.id,
                        ProviderCall.status.in_(["pending", "running"]),
                    )
                ).all()
                for call in calls:
                    call.status = "stale"
            session.commit()

    async def stop(self) -> None:
        """Cancel worker tasks cleanly."""
        self._started = False
        for worker in self._workers:
            worker.cancel()
        for tasks in self._job_tasks.values():
            for task in tasks:
                task.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    def _semaphore_for(self, provider_name: str) -> asyncio.Semaphore:
        if provider_name not in self._provider_sems:
            limit = self.settings.concurrency.per_provider.get(
                provider_name, self.settings.concurrency.default_per_provider
            )
            self._provider_sems[provider_name] = asyncio.Semaphore(max(1, limit))
        return self._provider_sems[provider_name]

    def _emit(self, job_id: str, event: str, data: dict[str, Any]) -> None:
        eid = self._next_id[job_id] or len(self._live[job_id]) + 1
        self._next_id[job_id] = eid + 1
        record = StreamEvent(id=eid, event=event, data=data)
        self._live[job_id].append(record)
        for q in list(self._subscribers[job_id]):
            q.put_nowait(record)

    def subscribe(self, job_id: str) -> asyncio.Queue[StreamEvent]:
        q: asyncio.Queue[StreamEvent] = asyncio.Queue(maxsize=500)
        self._subscribers[job_id].add(q)
        return q

    def unsubscribe(self, job_id: str, q: asyncio.Queue[StreamEvent]) -> None:
        self._subscribers[job_id].discard(q)

    def events_from_db(self, job_id: str) -> list[StreamEvent]:
        """Reconstruct the full SSE event history from provider_call rows."""
        with Session(self.cache.engine) as session:
            job = session.get(Job, job_id)
            if job is None:
                return []
            calls = session.exec(
                select(ProviderCall)
                .where(ProviderCall.job_id == job_id)
                .order_by(ProviderCall.started)
            ).all()
        events: list[StreamEvent] = []
        eid = 0
        for done_count, call in enumerate(calls):
            eid += 1
            events.append(
                StreamEvent(
                    eid,
                    "job.progress",
                    {
                        "job_id": job_id,
                        "status": job.status,
                        "done": done_count,
                        "total": job.total_providers,
                        "current_provider": call.provider,
                    },
                )
            )
            try:
                fields = json.loads(call.fields_json or "[]")
            except json.JSONDecodeError:
                fields = []
            for field in fields:
                eid += 1
                events.append(
                    StreamEvent(
                        eid,
                        "job.field",
                        {
                            "provider": call.provider,
                            "field": field,
                            "from_cache": call.status == "cache",
                            "raw_sha256": call.raw_sha256,
                        },
                    )
                )
            if call.error:
                eid += 1
                events.append(
                    StreamEvent(
                        eid,
                        "job.error",
                        {"provider": call.provider, "message": call.error},
                    )
                )
        if job.status in ("done", "failed", "cancelled"):
            eid += 1
            events.append(StreamEvent(eid, "job.done", {"job_id": job_id, "status": job.status}))
            summary = self.load_summary(job_id)
            if summary is not None:
                eid += 1
                events.append(StreamEvent(eid, "job.summary", summary))
        return events

    def load_summary(self, job_id: str) -> dict[str, Any] | None:
        cached = self._summaries.get(job_id)
        if cached is not None:
            return cached
        path = self.summaries_dir / f"{job_id}.json"
        if path.is_file():
            loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            self._summaries[job_id] = loaded
            return loaded
        return None

    def save_summary(self, job_id: str, summary: dict[str, Any]) -> None:
        self._summaries[job_id] = summary
        (self.summaries_dir / f"{job_id}.json").write_text(
            json.dumps(summary, default=str), encoding="utf-8"
        )

    def select_providers(
        self, req: JobCreateRequest, states: list[ProviderState]
    ) -> list[tuple[BaseProvider, bool, str | None]]:
        """Apply per-run toggles, tier flags, and kind filter; return (provider, enabled, reason)."""
        disabled = set(req.disabled_providers)
        enabled = set(req.enabled_providers)
        tiers = set(req.tiers)
        selected: list[tuple[BaseProvider, bool, str | None]] = []
        for state in states:
            p = state.provider
            if p.kind != req.subject_type and p.kind != "both":
                continue
            if p.name in disabled:
                continue
            if tiers and p.tier not in tiers and p.name not in enabled:
                continue
            if p.name in enabled:
                if p.requires_key and self.settings.key_for_env(p.key_env) is None:
                    selected.append((p, False, f"Missing key {p.key_env}"))
                    continue
                selected.append((p, True, None))
                continue
            selected.append((state.provider, state.enabled, state.reason))
        return selected

    def plan(self, req: JobCreateRequest) -> dict[str, Any]:
        """Dry-run provider plan and estimated cost without executing anything."""
        selected = self.select_providers(req, discover_providers(self.settings))
        entries = [
            PlanEntry(
                provider=p.name,
                tier=p.tier,
                cost_units=p.cost_units,
                enabled=ok,
                reason=reason,
            )
            for p, ok, reason in selected
        ]
        total = sum(e.cost_units for e in entries if e.enabled)
        return {
            "subject_type": req.subject_type,
            "subject_value": normalize_subject(req.subject_type, req.subject_value),
            "budget": self.settings.budget.max_cost_units_per_run,
            "estimated_cost_units": total,
            "providers": [e.model_dump() for e in entries],
        }

    def create_job(self, req: JobCreateRequest) -> Job:
        """Validate input, create subject/job/provider_call rows, and enqueue."""
        canonical = normalize_subject(req.subject_type, req.subject_value)
        selected = self.select_providers(req, discover_providers(self.settings))
        now = time.time()
        with Session(self.cache.engine) as session:
            subject = session.exec(
                select(Subject).where(
                    Subject.type == req.subject_type,
                    Subject.canonical_value == canonical,
                )
            ).first()
            if subject is None:
                subject = Subject(type=req.subject_type, canonical_value=canonical)
                session.add(subject)
                session.flush()
            subject.last_seen = now
            subject.run_count += 1

            job = Job(
                subject_type=req.subject_type,
                subject_value=canonical,
                status="queued",
                created_at=now,
                depth=req.depth,
                parent_job_id=req.parent_job_id,
                total_providers=sum(1 for _, ok, _ in selected if ok),
                reveal_secrets=req.reveal_secrets,
            )
            session.add(job)
            session.flush()
            for provider, ok, reason in selected:
                if not ok:
                    continue
                session.add(
                    ProviderCall(
                        job_id=job.id,
                        provider=provider.name,
                        status="skipped" if reason else "pending",
                        error=reason,
                    )
                )
            session.commit()
            job_id = job.id
        self._next_id[job_id] = 1
        self._emit(
            job_id,
            "job.progress",
            {
                "job_id": job_id,
                "status": "queued",
                "done": 0,
                "total": job.total_providers,
                "current_provider": None,
            },
        )
        self._queue.put_nowait(job_id)
        return job

    async def enqueue(self, job_id: str) -> None:
        self._queue.put_nowait(job_id)

    async def resume(self, job_id: str) -> bool:
        with Session(self.cache.engine) as session:
            job = session.get(Job, job_id)
            if job is None or job.status != "stale":
                return False
            job.status = "queued"
            job.error = None
            calls = session.exec(
                select(ProviderCall).where(
                    ProviderCall.job_id == job_id, ProviderCall.status == "stale"
                )
            ).all()
            for call in calls:
                call.status = "pending"
                call.error = None
            session.commit()
        await self.enqueue(job_id)
        return True

    async def cancel(self, job_id: str) -> bool:
        with Session(self.cache.engine) as session:
            job = session.get(Job, job_id)
            if job is None:
                return False
            if job.status in ("done", "failed", "cancelled"):
                return False
            job.status = "cancelled"
            job.finished_at = time.time()
            calls = session.exec(
                select(ProviderCall).where(
                    ProviderCall.job_id == job_id,
                    ProviderCall.status.in_(["pending", "running"]),
                )
            ).all()
            for call in calls:
                call.status = "cancelled"
            session.commit()
        for task in list(self._provider_tasks.get(job_id, {}).values()):
            task.cancel()
        for task in list(self._job_tasks.get(job_id, set())):
            task.cancel()
        self._emit(job_id, "job.done", {"job_id": job_id, "status": "cancelled"})
        return True

    async def _worker(self) -> None:
        while True:
            job_id = await self._queue.get()
            task = asyncio.create_task(self.run_job(job_id), name=f"job-{job_id[:8]}")
            self._job_tasks[job_id].add(task)
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as exc:  # noqa: BLE001 - never kill the worker pool
                logger.error("job_crashed", extra={"context": {"error": exc.__class__.__name__}})
                with Session(self.cache.engine) as session:
                    job = session.get(Job, job_id)
                    if job and job.status not in ("cancelled", "done"):
                        job.status = "failed"
                        job.error = exc.__class__.__name__
                        job.finished_at = time.time()
                        session.commit()
            finally:
                self._job_tasks[job_id].discard(task)
                self._queue.task_done()

    def _build_context(
        self, job: Job, reveal_secrets: bool, no_cache: bool = False
    ) -> ProviderContext:
        ctx = ProviderContext(
            normalized_input=job.subject_value,
            config=self.settings,
            raw_store=self.raw_store,
            job_id=job.id,
            reveal_secrets=reveal_secrets,
            no_cache=no_cache,
        )
        if job.subject_type == "phone":
            from phonenumbers import parse

            e164, parsed = normalize_phone(job.subject_value)
            ctx.e164 = e164
            ctx.parsed_phone = parse(e164, None)
            ctx.formats = format_variants(e164, ctx.parsed_phone)
        else:
            ctx.normalized_email = job.subject_value
            ctx.local_part, ctx.domain = job.subject_value.rsplit("@", 1)
        return ctx

    async def run_job(self, job_id: str, *, no_cache: bool = False) -> None:
        """Execute all pending provider calls with isolation, timeout, and budget."""
        with Session(self.cache.engine) as session:
            job = session.get(Job, job_id)
            if job is None or job.status in ("cancelled", "done", "failed"):
                return
            job.status = "running"
            job.started_at = time.time()
            calls = session.exec(
                select(ProviderCall)
                .where(ProviderCall.job_id == job_id, ProviderCall.status == "pending")
                .order_by(ProviderCall.started)
            ).all()
            subject_type = job.subject_type
            reveal_secrets = job.reveal_secrets
            total = job.total_providers
            done = session.exec(
                select(ProviderCall).where(
                    ProviderCall.job_id == job_id,
                    ProviderCall.status.in_(["done", "cache", "failed", "timeout", "skipped"]),
                )
            ).all()
            done_count = len(done)
            session.commit()

        providers = {s.provider.name: s.provider for s in discover_providers(self.settings)}
        ctx = self._build_context(job, reveal_secrets, no_cache)
        all_fields: list[FieldResult] = []
        errors: list[ProviderError] = []
        sources: list[str] = []
        cost_so_far = 0.0

        needs_http = any(providers[c.provider].network for c in calls if c.provider in providers)
        async with AsyncExitStack() as stack:
            client = (
                await stack.enter_async_context(
                    httpx.AsyncClient(timeout=self.settings.http_timeout, follow_redirects=True)
                )
                if needs_http
                else None
            )
            ctx.http_client = client

            for call in calls:
                provider = providers.get(call.provider)
                if provider is None:
                    continue
                budget = self.settings.budget.max_cost_units_per_run
                if self.settings.budget.hard_stop and cost_so_far + provider.cost_units > budget:
                    with Session(self.cache.engine) as s:
                        row = s.get(ProviderCall, call.id)
                        if row:
                            row.status = "skipped"
                            row.error = "Budget hard stop"
                            s.commit()
                    done_count += 1
                    self._emit(
                        job_id,
                        "job.progress",
                        {
                            "job_id": job_id,
                            "status": "running",
                            "done": done_count,
                            "total": total,
                            "current_provider": provider.name,
                        },
                    )
                    continue

                try:
                    async with self._global_sem, self._semaphore_for(provider.name):
                        with Session(self.cache.engine) as s:
                            row = s.get(ProviderCall, call.id)
                            if row:
                                row.status = "running"
                                s.commit()
                        self._emit(
                            job_id,
                            "job.progress",
                            {
                                "job_id": job_id,
                                "status": "running",
                                "done": done_count,
                                "total": total,
                                "current_provider": provider.name,
                            },
                        )
                        ctx.proxy_url = proxy_for(provider.name, self.settings)
                        timeout = self.settings.timeout_for(
                            getattr(provider, "timeout_kind", "default")
                        )
                        provider.bind(ctx)
                        task = asyncio.create_task(provider.run(ctx))
                        self._provider_tasks[job_id][provider.name] = task
                        try:
                            fields = await asyncio.wait_for(task, timeout=timeout)
                        finally:
                            self._provider_tasks[job_id].pop(provider.name, None)
                except asyncio.CancelledError:
                    raise
                except TimeoutError:
                    fields = []
                    err = f"Timeout after {timeout}s"
                    errors.append(
                        ProviderError(provider=provider.name, message=err, status="timeout")
                    )
                    self._finish_call(call.id, "timeout", [], err)
                    self._emit(
                        job_id,
                        "job.error",
                        {"provider": provider.name, "message": err, "status": "timeout"},
                    )
                    logger.warning(
                        "provider_timeout", extra={"context": {"provider": provider.name}}
                    )
                    done_count += 1
                    continue
                except Exception as exc:  # noqa: BLE001 - individual fatal isolation
                    fields = []
                    err = f"{exc.__class__.__name__}: {exc}"[:300]
                    errors.append(ProviderError(provider=provider.name, message=err))
                    self._finish_call(call.id, "failed", [], err)
                    self._emit(job_id, "job.error", {"provider": provider.name, "message": err})
                    logger.warning(
                        "provider_error",
                        extra={
                            "context": {"provider": provider.name, "error": exc.__class__.__name__}
                        },
                    )
                    done_count += 1
                    continue

                # Redact secrets unless --reveal-secrets was set on the job.
                if not reveal_secrets:
                    for field in fields:
                        if field.sensitive:
                            field.value = provider.redact_secrets(field.value, reveal=False)
                self._finish_call(call.id, "done", fields, None, raw_sha=ctx.artifact_sha256)
                if fields:
                    ttl = (
                        provider.ttl_days
                        if provider.ttl_days is not None
                        else self.settings.ttl_days.get(
                            "experimental" if provider.experimental else provider.cost_class, 7.0
                        )
                    )
                    self.cache.set(provider.name, ctx.normalized_input, fields, ttl)
                    all_fields.extend(fields)
                sources.append(provider.name)
                cost_so_far += provider.cost_units
                for field in fields:
                    self._emit(
                        job_id,
                        "job.field",
                        {
                            "provider": provider.name,
                            "field": field.model_dump(mode="json"),
                            "from_cache": False,
                            "raw_sha256": field.artifact_sha256,
                        },
                    )
                done_count += 1
                self._emit(
                    job_id,
                    "job.progress",
                    {
                        "job_id": job_id,
                        "status": "running",
                        "done": done_count,
                        "total": total,
                        "current_provider": provider.name,
                    },
                )

        if job.status == "cancelled":
            return
        self._finalize(job_id, subject_type, all_fields, sources, errors, cost_so_far)

    def _finish_call(
        self,
        call_id: str,
        status: str,
        fields: list[FieldResult],
        error: str | None,
        raw_sha: str | None = None,
    ) -> None:
        with Session(self.cache.engine) as s:
            row = s.get(ProviderCall, call_id)
            if row:
                row.status = status
                row.finished = time.time()
                row.error = error
                row.fields_json = json.dumps([f.model_dump(mode="json") for f in fields])
                if raw_sha:
                    row.raw_sha256 = raw_sha
                    sidecar = self.raw_store.read_sidecar(raw_sha)
                    if sidecar:
                        row.raw_path = f"data/raw/{raw_sha[:2]}/{raw_sha}.bin"
                        row.bytes = int(sidecar.get("bytes", 0))
                        row.http_status = sidecar.get("status")
                s.commit()

    def _finalize(
        self,
        job_id: str,
        subject_type: str,
        fields: list[FieldResult],
        sources: list[str],
        errors: list[ProviderError],
        cost_units: float,
    ) -> None:
        from .aggregator import build_deep_report
        from .diff import compute_diff, save_run
        from .graph import upsert_graph_from_fields

        report = build_deep_report(subject_type, fields, sources, errors, self.settings)
        snapshot_hash = hashlib.sha256(
            json.dumps(report["fields"], sort_keys=True, default=str).encode()
        ).hexdigest()
        changes = compute_diff(
            self.cache.engine,
            report["e164" if subject_type == "phone" else "email"],
            report["fields"],
            save=False,
        )
        report["changes"] = [c.model_dump() for c in changes]
        save_run(
            self.cache.engine,
            report["e164" if subject_type == "phone" else "email"],
            job_id,
            snapshot_hash,
            report["fields"],
        )
        upsert_graph_from_fields(
            self.cache.engine,
            report["e164" if subject_type == "phone" else "email"],
            subject_type,
            fields,
            job_id,
        )
        summary = {
            "report": report,
            "cost_units": round(cost_units, 3),
            "snapshot_hash": snapshot_hash,
        }
        self.save_summary(job_id, summary)
        with Session(self.cache.engine) as session:
            job = session.get(Job, job_id)
            if job:
                job.status = "done"
                job.finished_at = time.time()
                job.error = None
                session.commit()
        self._emit(
            job_id,
            "job.done",
            {"job_id": job_id, "status": "done", "cost_units": round(cost_units, 3)},
        )
        self._emit(job_id, "job.summary", summary)


async def with_timeout(awaitable: Any, timeout: float) -> Any:
    """Explicit timeout helper used by providers with per-step timeouts."""
    return await asyncio.wait_for(awaitable, timeout=timeout)
