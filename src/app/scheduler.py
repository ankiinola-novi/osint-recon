"""Asyncio watchlist scheduler: low-priority scheduled runs, diff-gated notifications."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from sqlmodel import Session, col, select

from .cases import get_or_create_subject
from .config import Settings
from .jobs import JobManager
from .models import Job, JobCreateRequest, Schedule, Subject
from .notifications import notify_if_changed

logger = logging.getLogger(__name__)


class Scheduler:
    """Polls enabled schedules for watchlisted subjects and notifies only on diffs."""

    def __init__(self, settings: Settings, jobs: JobManager) -> None:
        self.settings = settings
        self.jobs = jobs
        self._task: asyncio.Task[None] | None = None
        self._poll_seconds = float(getattr(settings, "scheduler_poll_seconds", 10.0))
        self._base_url = str(getattr(settings, "scheduler_base_url", "http://127.0.0.1:8000"))
        self._notify_cfg: dict[str, Any] = dict(getattr(settings, "notifications", {}) or {})

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="watchlist-scheduler")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def _active_subjects(self, session: Session) -> set[str]:
        active = session.exec(
            select(Job).where(col(Job.status).in_(["queued", "running"]))
        ).all()
        return {j.subject_value for j in active}

    def due_jobs(self) -> list[Schedule]:
        now = time.time()
        with Session(self.jobs.cache.engine) as session:
            rows = session.exec(
                select(Schedule).where(Schedule.enabled == True)  # noqa: E712
            ).all()
            active = self._active_subjects(session)
            due: list[Schedule] = []
            for row in rows:
                subject = session.get(Subject, row.subject_id)
                if subject is None or not subject.watchlist:
                    continue
                if row.next_run_at > now:
                    continue
                if subject.canonical_value in active:
                    continue  # skip entirely if a run is already active
                due.append(
                    Schedule(
                        id=row.id,
                        subject_id=row.subject_id,
                        interval_seconds=row.interval_seconds,
                        notifier=row.notifier,
                        target=row.target,
                    )
                )
        return due

    async def run_once(self) -> list[str]:
        """Trigger all due schedules once; returns created job IDs."""
        created: list[str] = []
        for schedule in self.due_jobs():
            with Session(self.jobs.cache.engine) as session:
                subject = session.get(Subject, schedule.subject_id)
                if subject is None:
                    continue
                subject_type, value = subject.type, subject.canonical_value
                active = self._active_subjects(session)
                if value in active:
                    continue
                schedule_row = session.get(Schedule, schedule.id)
                if schedule_row is not None:
                    schedule_row.last_run_at = time.time()
                    schedule_row.next_run_at = time.time() + schedule.interval_seconds
                    session.commit()
            try:
                job = self.jobs.create_job(
                    JobCreateRequest(subject_type=subject_type, subject_value=value),
                    low_priority=True,
                )
            except ValueError:
                continue
            created.append(job.id)
            asyncio.create_task(self._notify_after(job.id, value, schedule))
        return created

    async def _notify_after(self, job_id: str, subject: str, schedule: Schedule) -> None:
        deadline = time.monotonic() + 300
        summary = None
        while time.monotonic() < deadline:
            summary = self.jobs.load_summary(job_id)
            if summary is not None:
                break
            await asyncio.sleep(0.25)
        if summary is None:
            return
        changes = summary.get("report", {}).get("changes") or []
        if not changes:
            return  # mandatory: never notify on an empty diff
        await notify_if_changed(
            subject,
            changes,
            job_id,
            self._base_url,
            schedule.notifier,
            schedule.target,
            self._notify_cfg,
        )

    async def _loop(self) -> None:
        while True:
            try:
                await self.run_once()
            except Exception as exc:  # noqa: BLE001 - scheduler must never die
                logger.warning(
                    "scheduler_error", extra={"context": {"error": exc.__class__.__name__}}
                )
            await asyncio.sleep(self._poll_seconds)


def add_schedule(
    engine: Any,
    subject_type: str,
    value: str,
    interval_seconds: int,
    notifier: str = "ntfy",
    target: str = "",
) -> Schedule:
    with Session(engine) as session:
        subject = get_or_create_subject(session, subject_type, value)
        subject.watchlist = True
        row = session.exec(
            select(Schedule).where(
                Schedule.subject_id == subject.id, Schedule.notifier == notifier
            )
        ).first()
        if row is None:
            row = Schedule(
                subject_id=subject.id,
                interval_seconds=interval_seconds,
                notifier=notifier,
                target=target,
                next_run_at=time.time() + interval_seconds,
            )
            session.add(row)
        else:
            row.interval_seconds = interval_seconds
            row.target = target
            row.enabled = True
            row.next_run_at = time.time() + interval_seconds
        session.commit()
        session.refresh(row)
        return row
