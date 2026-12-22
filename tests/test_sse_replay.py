"""SSE replay-after-reconnect tests reconstructed from provider_call rows."""

from __future__ import annotations

import json
import time

from sqlmodel import Session

from app.cache import CacheStore
from app.config import Settings
from app.jobs import JobManager
from app.models import FieldResult, Job, ProviderCall
from app.raw_store import RawStore


def test_sse_replay_after_reconnect(tmp_path) -> None:
    settings = Settings(_env_file=None)
    settings.sqlite_path = str(tmp_path / "cache.db")
    settings.raw_dir = str(tmp_path / "raw")
    cache = CacheStore(settings)
    raw = RawStore(settings)
    manager = JobManager(settings, cache, raw)

    with Session(cache.engine) as session:
        job = Job(
            id="job-replay",
            subject_type="phone",
            subject_value="+923001234567",
            status="done",
            created_at=time.time(),
            total_providers=2,
        )
        session.add(job)
        for idx, name in enumerate(("phone_static", "libphonenumber_local")):
            fields = [FieldResult(key=f"k{idx}", value=name, confidence=85, source=name)]
            session.add(
                ProviderCall(
                    job_id="job-replay",
                    provider=name,
                    status="done",
                    started=time.time() + idx,
                    finished=time.time() + idx + 0.1,
                    fields_json=json.dumps([f.model_dump(mode="json") for f in fields]),
                )
            )
        session.commit()

    events = manager.events_from_db("job-replay")
    assert [e.event for e in events].count("job.progress") == 2
    assert [e.event for e in events].count("job.field") == 2
    assert events[-1].event == "job.done"
    assert [e.id for e in events] == list(range(1, len(events) + 1))

    # Reconnect with Last-Event-ID=2 should replay only events 3..N.
    replayed = [e for e in events if e.id > 2]
    assert replayed[0].event == "job.progress"
    assert replayed[1].event == "job.field"
    assert any(e.event == "job.done" for e in replayed)
