"""Batch B: at-rest encryption, age backups/restore, bearer auth, presets."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pyrage
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pyrage import x25519

from app.auth import current_token_hash
from app.backup import BackupError, create_backup, restore_backup
from app.cache import CacheStore
from app.config import Settings, get_settings
from app.jobs import JobManager
from app.middleware import APIKeyGateMiddleware
from app.raw_store import RawStore
from app.routes import get_jobs, get_raw
from app.routes_ext import router as workflow_router


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values = {
        "sqlite_path": str(tmp_path / "cache.db"),
        "raw_dir": str(tmp_path / "raw"),
        "encryption_key_path": str(tmp_path / "encryption.key"),
        "age_identity_path": str(tmp_path / "age.key"),
        "encrypt_raw": True,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_quick_preset_is_offline_and_smtp_deep_off_by_default() -> None:
    settings = Settings(_env_file=None)
    assert settings.presets["quick"].tiers == ["static"]
    assert settings.provider_defaults["smtp_deep"].enabled is False


def test_raw_store_encrypts_at_rest_and_migrates_legacy(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    raw = RawStore(settings)
    sha, _, _ = raw.save("phone_static", "job1", body=b"secret artifact", url="http://x")

    bin_path = tmp_path / "raw" / sha[:2] / f"{sha}.bin"
    sidecar_path = tmp_path / "raw" / sha[:2] / f"{sha}.json"
    assert b"secret artifact" not in bin_path.read_bytes()
    assert sidecar_path.read_bytes().startswith(b"OSINT1\n")
    assert raw.read_bytes(sha) == b"secret artifact"

    # A fresh store with the same key still reads the ciphertext.
    assert RawStore(settings).read_bytes(sha) == b"secret artifact"

    # Legacy plaintext is migrated on startup.
    legacy_sha = "b" * 64
    legacy_dir = tmp_path / "raw" / legacy_sha[:2]
    legacy_dir.mkdir(parents=True)
    (legacy_dir / f"{legacy_sha}.bin").write_bytes(b"legacy")
    (legacy_dir / f"{legacy_sha}.json").write_text(
        json.dumps({"sha256": legacy_sha, "saved_at": "2020-01-01T00:00:00Z"})
    )
    migrated = RawStore(settings)
    assert migrated.read_bytes(legacy_sha) == b"legacy"
    assert migrated.read_sidecar(legacy_sha)["encrypted"] is True


def test_age_backup_and_restore_roundtrip(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    cache = CacheStore(settings)
    raw = RawStore(settings)
    jobs = JobManager(settings, cache, raw)
    sha, _, _ = raw.save("phone_static", "job1", body=b"artifact-bytes", url="http://x")
    cache.set("phone_static", "+923001234567", [], 7)

    backup = create_backup(settings)
    assert backup.startswith(b"age-encryption.org/v1\n")
    assert b"artifact-bytes" not in backup

    # Wipe the live store, then restore from the backup.
    for suffix in ("", "-wal", "-shm"):
        (tmp_path / f"cache.db{suffix}").unlink(missing_ok=True)
    import shutil

    shutil.rmtree(tmp_path / "raw")
    shutil.rmtree(tmp_path / "jobs", ignore_errors=True)

    restored = asyncio.run(restore_backup(settings, backup, jobs))
    assert restored["ok"] is True
    assert restored["raw_files"] == 1
    assert raw.read_bytes(sha) == b"artifact-bytes"
    assert cache.get("phone_static", "+923001234567") == []


def test_backup_restore_empty_raw_dir(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    cache = CacheStore(settings)
    raw = RawStore(settings)
    jobs = JobManager(settings, cache, raw)
    cache.set("phone_static", "+923001234567", [], 7)

    backup = create_backup(settings)
    shutil.rmtree(tmp_path / "raw")
    result = asyncio.run(restore_backup(settings, backup, jobs))
    assert result["ok"] is True
    assert (tmp_path / "raw").is_dir()
    assert cache.get("phone_static", "+923001234567") == []


def test_restore_rejects_wrong_or_unencrypted_archive(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    cache = CacheStore(settings)
    raw = RawStore(settings)
    jobs = JobManager(settings, cache, raw)
    try:
        asyncio.run(restore_backup(settings, b"not a backup", jobs))
    except BackupError:
        pass
    else:
        raise AssertionError("expected BackupError")


def test_backup_restore_endpoints(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    cache = CacheStore(settings)
    raw = RawStore(settings)
    jobs = JobManager(settings, cache, raw)
    sha, _, _ = raw.save("phone_static", "job1", body=b"artifact-bytes", url="http://x")
    cache.set("phone_static", "+923001234567", [], 7)

    app = FastAPI()
    app.include_router(workflow_router)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_jobs] = lambda: jobs
    app.dependency_overrides[get_raw] = lambda: raw
    client = TestClient(app)

    backup = client.get("/api/backup")
    assert backup.status_code == 200
    assert backup.content.startswith(b"age-encryption.org/v1\n")

    refused = client.post(
        "/api/restore",
        files={"file": ("backup.age", backup.content)},
        params={"force": False},
    )
    assert refused.status_code == 409

    for suffix in ("", "-wal", "-shm"):
        (tmp_path / f"cache.db{suffix}").unlink(missing_ok=True)
    shutil.rmtree(tmp_path / "raw")
    shutil.rmtree(tmp_path / "jobs", ignore_errors=True)

    restored = client.post(
        "/api/restore",
        files={"file": ("backup.age", backup.content)},
        params={"force": True},
    )
    assert restored.status_code == 200
    assert restored.json()["ok"] is True
    assert raw.read_bytes(sha) == b"artifact-bytes"

    dry = client.post("/api/prune")
    assert dry.status_code == 200
    assert dry.json()["dry_run"] is True


def test_restore_rejects_malformed_archive(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    cache = CacheStore(settings)
    raw = RawStore(settings)
    jobs = JobManager(settings, cache, raw)
    identity = x25519.Identity.generate()
    (tmp_path / "age.key").write_text(str(identity) + "\n")
    malformed = pyrage.encrypt(b"definitely not a tar archive", [identity.to_public()])
    with pytest.raises(BackupError):
        asyncio.run(restore_backup(settings, malformed, jobs))


def test_bearer_auth_bootstrap_rotation_and_enforcement(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        auth_enabled=True,
        auth_token_file=str(tmp_path / "auth_token"),
        auth_token_hash=None,
    )
    app = FastAPI()
    app.add_middleware(APIKeyGateMiddleware, settings=settings)
    app.include_router(workflow_router)
    app.dependency_overrides[get_settings] = lambda: settings

    @app.get("/api/protected")
    def protected() -> dict[str, str]:
        return {"ok": "yes"}

    client = TestClient(app)
    assert client.get("/api/protected").status_code == 401

    first = client.post("/api/token/rotate")
    assert first.status_code == 200
    token = first.json()["token"]
    assert current_token_hash(settings) == first.json()["token_sha256"]

    assert client.get("/api/protected").status_code == 401
    assert client.get("/api/protected", headers={"Authorization": f"Bearer {token}"}).json() == {
        "ok": "yes"
    }

    rotated = client.post("/api/token/rotate", headers={"Authorization": f"Bearer {token}"})
    assert rotated.status_code == 200
    new_token = rotated.json()["token"]
    assert (
        client.get("/api/protected", headers={"Authorization": f"Bearer {token}"}).status_code
        == 401
    )
    assert (
        client.get("/api/protected", headers={"Authorization": f"Bearer {new_token}"}).status_code
        == 200
    )
