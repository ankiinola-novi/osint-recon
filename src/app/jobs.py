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
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import httpx
from sqlmodel import Session, col, select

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
    r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$"
)
SECRET_IN_TEXT_RE = re.compile(
    r"(?i)((?:api[_-]?key|access[_-]?key|key|token|apikey|bearer)[=:/\s]+)"
    r"([A-Za-z0-9._\-%]{6,})"
)


def scrub_secrets(text: str) -> str:
    """Remove credential-like values that may appear in exception strings or URLs."""
    return SECRET_IN_TEXT_RE.sub(lambda m: f"{m.group(1)}[redacted]", text)


def redact_field_value(value: Any) -> Any:
    """Recursively redact sensitive field values when secrets are not revealed."""
    if isinstance(value, dict):
        return {k: redact_field_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_field_value(v) for v in value]
    if isinstance(value, str) and value:
        digest = hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()[:16]
        return f"[redacted sha256:{digest}]"
    return value


@dataclass(frozen=True)
class StreamEvent:
    id: int
    event: str
    data: dict[str, Any]


@dataclass(frozen=True)
class PendingCall:
    """Detached copy of a queued ProviderCall row safe to use after session.commit()."""

    id: str
    provider: str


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
        self._low_queue: asyncio.Queue[str] = asyncio.Queue()
        self._workers: list[asyncio.Task[None]] = []
        self._job_tasks: dict[str, set[asyncio.Task[None]]] = defaultdict(set)
        self._provider_tasks: dict[str, dict[str, asyncio.Task[Any]]] = defaultdict(dict)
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
                select(Job).where(col(Job.status).in_(["queued", "running"]))
            ).all()
            for job in interrupted:
                job.status = "stale"
                job.error = "Interrupted by restart; re-queue via POST /api/jobs/{id}/resume"
                calls = session.exec(
                    select(ProviderCall).where(
                        ProviderCall.job_id == job.id,
                        col(ProviderCall.status).in_(["pending", "running"]),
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

    def live_events(self, job_id: str) -> list[StreamEvent]:
        """Return the in-process event buffer for exact Last-Event-ID replay."""
        return list(self._live.get(job_id, []))

    def events_from_db(self, job_id: str) -> list[StreamEvent]:
        """Reconstruct the full SSE event history from provider_call rows."""
        with Session(self.cache.engine) as session:
            job = session.get(Job, job_id)
            if job is None:
                return []
            calls = session.exec(
                select(ProviderCall)
                .where(ProviderCall.job_id == job_id)
                .order_by(col(ProviderCall.started))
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
        """Apply toggles, tier flags, and kind filter; return (provider, enabled, reason)."""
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

    def create_job(self, req: JobCreateRequest, *, low_priority: bool = False) -> Job:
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
                no_cache=req.no_cache,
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
            created = Job(
                id=job.id,
                status=job.status,
                subject_type=job.subject_type,
                subject_value=job.subject_value,
                total_providers=job.total_providers,
                depth=job.depth,
                parent_job_id=job.parent_job_id,
                no_cache=job.no_cache,
            )
        job_id = created.id
        self._next_id[job_id] = 1
        self._emit(
            job_id,
            "job.progress",
            {
                "job_id": job_id,
                "status": "queued",
                "done": 0,
                "total": created.total_providers,
                "current_provider": None,
            },
        )
        if low_priority:
            self._low_queue.put_nowait(job_id)
        else:
            self._queue.put_nowait(job_id)
        return created

    async def enqueue(self, job_id: str) -> None:
        self._queue.put_nowait(job_id)

    async def enqueue_low(self, job_id: str) -> None:
        self._low_queue.put_nowait(job_id)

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
                    col(ProviderCall.status).in_(["pending", "running"]),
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
            # Interactive jobs always drain before scheduled low-priority ones,
            # without blocking on an empty low-priority queue.
            hi = asyncio.create_task(self._queue.get())
            lo = asyncio.create_task(self._low_queue.get())
            done, pending = await asyncio.wait({hi, lo}, return_when=asyncio.FIRST_COMPLETED)
            low = hi not in done
            job_id = lo.result() if low else hi.result()
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            with Session(self.cache.engine) as session:
                row = session.get(Job, job_id)
                bypass = bool(row.no_cache) if row is not None else False
            task = asyncio.create_task(
                self.run_job(job_id, no_cache=bypass), name=f"job-{job_id[:8]}"
            )
            self._job_tasks[job_id].add(task)
            try:
                await task
            except asyncio.CancelledError:
                # Propagate shutdown cancellation so stop() does not wait forever.
                raise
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
                (self._low_queue if low else self._queue).task_done()

    def _build_context(
        self,
        job_id: str,
        subject_type: str,
        subject_value: str,
        reveal_secrets: bool,
        no_cache: bool = False,
    ) -> ProviderContext:
        ctx = ProviderContext(
            normalized_input=subject_value,
            config=self.settings,
            raw_store=self.raw_store,
            job_id=job_id,
            reveal_secrets=reveal_secrets,
            no_cache=no_cache,
        )
        if subject_type == "phone":
            from phonenumbers import parse

            e164, parsed = normalize_phone(subject_value)
            ctx.e164 = e164
            ctx.parsed_phone = parse(e164, None)
            ctx.formats = format_variants(e164, ctx.parsed_phone)
        else:
            ctx.normalized_email = subject_value
            ctx.local_part, ctx.domain = subject_value.rsplit("@", 1)
        return ctx

    async def run_job(self, job_id: str, *, no_cache: bool = False) -> None:
        """Fan out pending providers concurrently with isolation, timeouts, cache, and budget."""
        with Session(self.cache.engine) as session:
            job = session.get(Job, job_id)
            if job is None or job.status in ("cancelled", "done", "failed"):
                return
            job.status = "running"
            job.started_at = time.time()
            calls = [
                PendingCall(id=c.id, provider=c.provider)
                for c in session.exec(
                    select(ProviderCall)
                    .where(ProviderCall.job_id == job_id, ProviderCall.status == "pending")
                    .order_by(col(ProviderCall.started))
                ).all()
            ]
            subject_type = str(job.subject_type)
            subject_value = str(job.subject_value)
            reveal_secrets = bool(job.reveal_secrets)
            total = int(job.total_providers)
            done = session.exec(
                select(ProviderCall).where(
                    ProviderCall.job_id == job_id,
                    col(ProviderCall.status).in_(["done", "cache", "failed", "timeout", "skipped"]),
                )
            ).all()
            done_count = len(done)
            session.commit()

        providers = {s.provider.name: s.provider for s in discover_providers(self.settings)}
        ctx_base = self._build_context(
            job_id, subject_type, subject_value, reveal_secrets, no_cache
        )
        all_fields: list[FieldResult] = []
        errors: list[ProviderError] = []
        sources: list[str] = []
        cost_so_far = 0.0
        state_lock = asyncio.Lock()
        db_lock = asyncio.Lock()
        budget = float(self.settings.budget.max_cost_units_per_run)

        needs_http = any(providers[c.provider].network for c in calls if c.provider in providers)
        async with AsyncExitStack() as stack:
            client = (
                await stack.enter_async_context(
                    httpx.AsyncClient(timeout=self.settings.http_timeout, follow_redirects=True)
                )
                if needs_http
                else None
            )
            ctx_base.http_client = client

            async def progress(current_provider: str | None) -> None:
                async with state_lock:
                    done_now = done_count
                self._emit(
                    job_id,
                    "job.progress",
                    {
                        "job_id": job_id,
                        "status": "running",
                        "done": done_now,
                        "total": total,
                        "current_provider": current_provider,
                    },
                )

            async def emit_fields(
                provider_name: str, fields: list[FieldResult], cached: bool
            ) -> None:
                for field in fields:
                    self._emit(
                        job_id,
                        "job.field",
                        {
                            "provider": provider_name,
                            "field": field.model_dump(mode="json"),
                            "from_cache": cached or field.from_cache,
                            "raw_sha256": field.artifact_sha256,
                        },
                    )

            async def complete_call(
                call: PendingCall,
                status: str,
                fields: list[FieldResult],
                error: str | None = None,
                raw_sha: str | None = None,
            ) -> None:
                async with db_lock:
                    self._finish_call(call.id, status, fields, error, raw_sha=raw_sha)

            async def set_call_status(call_id: str, status: str, error: str | None = None) -> None:
                async with db_lock:
                    with Session(self.cache.engine) as s:
                        row = s.get(ProviderCall, call_id)
                        if row is not None:
                            row.status = status
                            if error is not None:
                                row.error = error
                            s.commit()

            async def execute(call: PendingCall) -> None:
                nonlocal done_count, cost_so_far
                provider = providers.get(call.provider)
                if provider is None:
                    return
                timeout = self.settings.timeout_for(getattr(provider, "timeout_kind", "default"))

                # Cache hits cost nothing, make no network calls, and carry a 0.9x scoring factor.
                if not no_cache:
                    cached = self.cache.get(provider.name, ctx_base.normalized_input)
                    if cached is not None:
                        await complete_call(call, "cache", cached)
                        async with state_lock:
                            all_fields.extend(cached)
                            sources.append(provider.name)
                            done_count += 1
                        await emit_fields(provider.name, cached, True)
                        await progress(provider.name)
                        return

                async with state_lock:
                    if (
                        self.settings.budget.hard_stop
                        and cost_so_far + provider.cost_units > budget
                    ):
                        over_budget = True
                    else:
                        cost_so_far += provider.cost_units
                        over_budget = False
                if over_budget:
                    await set_call_status(call.id, "skipped", "Budget hard stop")
                    async with state_lock:
                        done_count += 1
                    await progress(provider.name)
                    return

                try:
                    async with self._global_sem, self._semaphore_for(provider.name):
                        await set_call_status(call.id, "running")
                        await progress(provider.name)
                        # Fresh context per provider: artifact_sha256 and proxy_url must not race.
                        ctx = replace(ctx_base, proxy_url=proxy_for(provider.name, self.settings))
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
                    err = f"Timeout after {timeout}s"
                    await complete_call(call, "timeout", [], err)
                    async with state_lock:
                        errors.append(
                            ProviderError(provider=provider.name, message=err, status="timeout")
                        )
                        done_count += 1
                    self._emit(
                        job_id,
                        "job.error",
                        {"provider": provider.name, "message": err, "status": "timeout"},
                    )
                    logger.warning(
                        "provider_timeout", extra={"context": {"provider": provider.name}}
                    )
                    await progress(provider.name)
                    return
                except Exception as exc:  # noqa: BLE001 - individual fatal isolation
                    err = scrub_secrets(f"{exc.__class__.__name__}: {exc}")[:300]
                    await complete_call(call, "failed", [], err)
                    async with state_lock:
                        errors.append(ProviderError(provider=provider.name, message=err))
                        done_count += 1
                    self._emit(job_id, "job.error", {"provider": provider.name, "message": err})
                    logger.warning(
                        "provider_error",
                        extra={
                            "context": {"provider": provider.name, "error": exc.__class__.__name__}
                        },
                    )
                    await progress(provider.name)
                    return

                # Redact secrets unless --reveal-secrets was set on the job.
                if not reveal_secrets:
                    for field in fields:
                        if field.sensitive:
                            field.value = redact_field_value(field.value)
                await complete_call(call, "done", fields, None, raw_sha=ctx.artifact_sha256)
                if fields:
                    ttl = (
                        provider.ttl_days
                        if provider.ttl_days is not None
                        else self.settings.ttl_days.get(
                            "experimental" if provider.experimental else provider.cost_class, 7.0
                        )
                    )
                    self.cache.set(provider.name, ctx.normalized_input, fields, ttl)
                    async with state_lock:
                        all_fields.extend(fields)
                        sources.append(provider.name)
                        done_count += 1
                    await emit_fields(provider.name, fields, False)
                else:
                    async with state_lock:
                        done_count += 1
                await progress(provider.name)

            await asyncio.gather(*(execute(call) for call in calls))

        with Session(self.cache.engine) as session:
            current = session.get(Job, job_id)
            if current is None or current.status == "cancelled":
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
        from .diff import changed_since, compute_diff, save_run
        from .graph import upsert_graph_from_fields

        report = build_deep_report(subject_type, fields, sources, errors, self.settings)
        subject_value = report["e164" if subject_type == "phone" else "email"]
        field_map = {entry["key"]: entry["value"] for entry in report["fields"]}
        snapshot_hash = hashlib.sha256(
            json.dumps(field_map, sort_keys=True, default=str).encode()
        ).hexdigest()
        changes = compute_diff(self.cache.engine, subject_value, field_map, save=False)
        report["changes"] = [c.model_dump() for c in changes]
        report["changed_since"] = changed_since(self.cache.engine, subject_value)
        save_run(self.cache.engine, subject_value, job_id, snapshot_hash, field_map)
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
