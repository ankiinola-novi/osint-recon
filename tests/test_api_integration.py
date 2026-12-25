"""HTTP integration: 202 job submit, SSE Last-Event-ID replay, explain, diff, graph, expand."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.models import FieldResult
from app.providers.base_provider import BaseProvider, ProviderContext
from app.registry import ProviderState


class StubProvider(BaseProvider):
    name = "stub_provider"
    kind = "phone"
    tier = "static"
    reliability = 0.85
    network = False
    declared_fields = frozenset({"carrier", "whatsapp_name"})

    def __init__(self, carrier: str = "Jazz") -> None:
        self.carrier = carrier

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        return [
            self.make_field("carrier", self.carrier, 85),
            self.make_field("whatsapp_name", "Ayesha Khattak", 90),
        ]


@pytest.fixture
def api_client(tmp_path: Path) -> Iterator[TestClient]:
    import os

    os.environ["OSINT_SQLITE_PATH"] = str(tmp_path / "cache.db")
    os.environ["OSINT_LOG_PATH"] = str(tmp_path / "app.log")
    os.environ["OSINT_RAW_DIR"] = str(tmp_path / "raw")
    from app.config import get_settings
    from app.main import app

    get_settings.cache_clear()
    with patch("app.jobs.discover_providers", return_value=[ProviderState(StubProvider(), True)]):
        with patch(
            "app.routes.discover_providers", return_value=[ProviderState(StubProvider(), True)]
        ):
            with TestClient(app) as client:
                yield client


def _wait_done(client: TestClient, job_id: str) -> dict:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        resp = client.get(f"/api/jobs/{job_id}/report")
        if resp.status_code == 200:
            return resp.json()
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_job_submit_sse_explain_diff_and_expand(api_client: TestClient) -> None:
    resp = api_client.post(
        "/api/jobs", json={"subject_type": "phone", "subject_value": "+923001234567"}
    )
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    summary = _wait_done(api_client, job_id)
    assert summary["report"]["carrier"] == "Jazz"
    assert summary["report"]["changes"] == []
    assert summary["report"]["changed_since"] is None
    assert all(f["source"] for f in summary["report"]["fields"])

    explain = api_client.get(f"/api/jobs/{job_id}/explain").json()
    assert explain["evidence"]
    assert explain["fields"][0]["candidates"]

    # SSE full stream and reconnect with Last-Event-ID replay.
    full = api_client.get(f"/api/jobs/{job_id}/stream")
    assert full.status_code == 200
    events = [line for line in full.text.splitlines() if line.startswith("event: ")]
    assert "event: job.progress" in events
    assert "event: job.field" in events
    assert "event: job.done" in events
    assert "event: job.summary" in events
    replay = api_client.get(f"/api/jobs/{job_id}/stream", headers={"Last-Event-ID": "1"})
    assert "id: 1\n" not in replay.text
    assert "event: job.summary" in replay.text

    # Graph edges emitted from high-confidence fields and expansion avoids cycles.
    graph = api_client.get("/api/graph").json()
    assert any(n["type"] == "name" and n["value"] == "Ayesha Khattak" for n in graph["nodes"])
    assert "<graphml" in api_client.get("/api/graph/graphml").text
    assert "flowchart LR" in api_client.get("/api/graph/mermaid").text
    expanded = api_client.post(f"/api/jobs/{job_id}/expand").json()
    assert isinstance(expanded["enqueued"], list)
    assert job_id not in expanded["enqueued"]


def test_diff_between_runs(tmp_path: Path) -> None:
    from app.cache import CacheStore
    from app.config import Settings
    from app.diff import changed_since, compute_diff, save_run

    settings = Settings(_env_file=None)
    settings.sqlite_path = str(tmp_path / "diff.db")
    cache = CacheStore(settings)
    assert compute_diff(cache.engine, "+923001234567", {"carrier": "Jazz"}) == []
    save_run(cache.engine, "+923001234567", "job-1", "h1", {"carrier": "Jazz"})
    since = changed_since(cache.engine, "+923001234567")
    assert since is not None
    changes = compute_diff(cache.engine, "+923001234567", {"carrier": "Zong"})
    assert changes[0].field == "carrier"
    assert changes[0].before == "Jazz"
    assert changes[0].after == "Zong"
    assert changes[0].direction == "changed"
