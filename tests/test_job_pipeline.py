"""Async job pipeline tests: fan-out, cache factor, timeouts, cancellation, budget, CLI."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from sqlmodel import Session, select

from app.cache import CacheStore
from app.config import Settings
from app.jobs import JobManager
from app.models import FieldResult, Job, JobCreateRequest, ProviderCall
from app.providers.base_provider import BaseProvider, ProviderContext
from app.raw_store import RawStore
from app.registry import ProviderState


class FakeProvider(BaseProvider):
    """Deterministic in-process provider for pipeline tests."""

    name = "fake"
    kind = "phone"
    tier = "static"
    reliability = 0.8
    cost_units = 0.0
    network = False
    declared_fields = frozenset({"carrier"})

    def __init__(
        self,
        name: str = "fake",
        delay: float = 0.0,
        fail: bool = False,
        value: Any = "Jazz",
        cost_units: float = 0.0,
    ) -> None:
        self.name = name
        self.delay = delay
        self.fail = fail
        self.value = value
        self.cost_units = cost_units
        self.calls = 0

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("simulated api_key=SUPERSECRET123 failure")
        return [self.make_field("carrier", self.value, 80)]


def _settings(tmp_path: Path) -> Settings:
    s = Settings(_env_file=None)
    s.sqlite_path = str(tmp_path / "cache.db")
    s.raw_dir = str(tmp_path / "raw")
    s.log_path = str(tmp_path / "app.log")
    s.concurrency.max_providers = 8
    s.budget.max_cost_units_per_run = 20.0
    s.budget.hard_stop = True
    s.timeouts.default = 2.0
    return s


def _manager(tmp_path: Path, providers: list[FakeProvider]) -> JobManager:
    settings = _settings(tmp_path)
    manager = JobManager(settings, CacheStore(settings), RawStore(settings))
    states = [ProviderState(p, True) for p in providers]
    patcher = patch("app.jobs.discover_providers", return_value=states)
    patcher.start()
    # Patch is stopped explicitly via manager shutdown helper in tests.
    manager._patcher = patcher  # type: ignore[attr-defined]
    return manager


def stop_manager(manager: JobManager) -> None:
    manager._patcher.stop()  # type: ignore[attr-defined]


async def wait_summary(manager: JobManager, job_id: str, timeout: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        summary = manager.load_summary(job_id)
        if summary is not None:
            return summary
        await asyncio.sleep(0.02)
    raise AssertionError("job did not finish in time")


@pytest.mark.asyncio
async def test_concurrent_fanout_isolation_and_cache_factor(tmp_path: Path) -> None:
    good = FakeProvider("good", delay=0.15, value="Jazz")
    bad = FakeProvider("bad", delay=0.05, fail=True)
    manager = _manager(tmp_path, [good, bad])
    manager.start()
    try:
        started = time.monotonic()
        job = manager.create_job(
            JobCreateRequest(subject_type="phone", subject_value="+923001234567")
        )
        summary = await wait_summary(manager, job.id)
        elapsed = time.monotonic() - started
        assert elapsed < 0.35, f"providers did not fan out concurrently ({elapsed:.2f}s)"
        assert good.calls == 1 and bad.calls == 1
        fresh_score = next(f["score"] for f in summary["report"]["fields"] if f["key"] == "carrier")
        assert any(e["provider"] == "bad" for e in summary["report"]["errors"])
        assert "SUPERSECRET123" not in str(summary["report"]["errors"])

        # Second run is served from cache with a 0.9x log-odds weight.
        job2 = manager.create_job(
            JobCreateRequest(subject_type="phone", subject_value="+923001234567")
        )
        summary2 = await wait_summary(manager, job2.id)
        assert good.calls == 1, "cached provider should not execute again"
        cached_field = next(f for f in summary2["report"]["fields"] if f["key"] == "carrier")
        assert cached_field["from_cache"] is True
        assert cached_field["score"] < fresh_score
        assert abs(cached_field["score"] - fresh_score * 0.9) < 0.01
    finally:
        await manager.stop()
        stop_manager(manager)


@pytest.mark.asyncio
async def test_provider_timeout_enforced(tmp_path: Path) -> None:
    slow = FakeProvider("slow", delay=0.5)
    manager = _manager(tmp_path, [slow])
    manager.settings.timeouts.default = 0.05
    manager.start()
    try:
        job = manager.create_job(
            JobCreateRequest(subject_type="phone", subject_value="+923001234567")
        )
        summary = await wait_summary(manager, job.id)
        with Session(manager.cache.engine) as session:
            call = session.exec(select(ProviderCall).where(ProviderCall.job_id == job.id)).first()
            assert call is not None and call.status == "timeout"
        assert summary["report"]["errors"][0]["status"] == "timeout"
    finally:
        await manager.stop()
        stop_manager(manager)


@pytest.mark.asyncio
async def test_cancel_and_stale_resume(tmp_path: Path) -> None:
    slow = FakeProvider("slow", delay=2.0)
    manager = _manager(tmp_path, [slow])
    manager.start()
    try:
        job = manager.create_job(
            JobCreateRequest(subject_type="phone", subject_value="+923001234567")
        )
        await asyncio.sleep(0.05)
        assert await manager.cancel(job.id) is True
        with Session(manager.cache.engine) as session:
            assert session.get(Job, job.id).status == "cancelled"

        # Simulate an interrupted job left in the DB before a restart.
        with Session(manager.cache.engine) as session:
            stale = Job(
                subject_type="phone",
                subject_value="+923001234567",
                status="running",
                total_providers=1,
            )
            session.add(stale)
            session.flush()
            session.add(ProviderCall(job_id=stale.id, provider="slow", status="running"))
            session.commit()
            stale_id = stale.id
        manager2 = _manager(tmp_path, [FakeProvider("slow", delay=0.0)])
        manager2.start()
        try:
            with Session(manager2.cache.engine) as session:
                assert session.get(Job, stale_id).status == "stale"
                call = session.exec(
                    select(ProviderCall).where(ProviderCall.job_id == stale_id)
                ).first()
                assert call is not None and call.status == "stale"
            assert await manager2.resume(stale_id) is True
            summary = await wait_summary(manager2, stale_id)
            assert summary["report"]["fields"]
        finally:
            await manager2.stop()
            stop_manager(manager2)
    finally:
        await manager.stop()
        stop_manager(manager)


@pytest.mark.asyncio
async def test_budget_hard_stop(tmp_path: Path) -> None:
    expensive = FakeProvider("expensive", cost_units=3.0, value="Jazz")
    other = FakeProvider("other", cost_units=3.0, value="Zong")
    manager = _manager(tmp_path, [expensive, other])
    manager.settings.budget.max_cost_units_per_run = 3.0
    manager.start()
    try:
        job = manager.create_job(
            JobCreateRequest(subject_type="phone", subject_value="+923001234567")
        )
        await wait_summary(manager, job.id)
        assert expensive.calls + other.calls <= 1
        with Session(manager.cache.engine) as session:
            statuses = [
                c.status
                for c in session.exec(
                    select(ProviderCall).where(ProviderCall.job_id == job.id)
                ).all()
            ]
            assert "skipped" in statuses
    finally:
        await manager.stop()
        stop_manager(manager)


def test_replay_prune_and_dry_run_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import json

    from app.replay import main as replay_main

    provider = FakeProvider("fake")
    manager = _manager(tmp_path, [provider])

    async def run() -> str:
        manager.start()
        try:
            job = manager.create_job(
                JobCreateRequest(subject_type="phone", subject_value="+923001234567")
            )
            await wait_summary(manager, job.id)
            return job.id
        finally:
            await manager.stop()

    job_id = asyncio.run(run())
    stop_manager(manager)
    assert (
        replay_main(["--dry-run", "--subject-type", "phone", "--subject-value", "+923001234567"])
        == 0
    )
    plan = json.loads(capsys.readouterr().out)
    assert "estimated_cost_units" in plan
    assert replay_main(["--replay", job_id]) == 0
    assert isinstance(json.loads(capsys.readouterr().out), list)
    assert replay_main(["--prune", "--days", "90"]) == 0
