"""Network-free test fixtures using a temporary SQLite cache."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    data_dir: Path = tmp_path_factory.mktemp("osint-data")
    os.environ["OSINT_SQLITE_PATH"] = str(data_dir / "cache.db")
    os.environ["OSINT_LOG_PATH"] = str(data_dir / "app.log")

    from app.config import get_settings
    from app.main import app

    get_settings.cache_clear()
    with TestClient(app) as test_client:
        yield test_client
