"""Age-encrypted full backups and restore.

A backup is a gzip tar archive containing the SQLite cache/database, the raw
artifact store, job summaries, the audit log, and the raw-store encryption key.
The tar is encrypted with age to a X25519 identity stored in data/age.key
(0600). Keep that identity offline: without it a backup cannot be decrypted.
"""

from __future__ import annotations

import io
import json
import logging
import shutil
import sqlite3
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyrage
from pyrage import x25519

from .config import PROJECT_ROOT, Settings
from .crypto import load_or_create_key
from .jobs import JobManager

BACKUP_VERSION = 1
MANIFEST_NAME = "manifest.json"
SQLITE_NAME = "cache.db"


class BackupError(Exception):
    """Raised when a backup cannot be created, decrypted, or validated."""


def _age_identity(settings: Settings, *, create: bool) -> x25519.Identity:
    path = settings.resolve_path(settings.age_identity_path)
    if path.is_file():
        return x25519.Identity.from_str(path.read_text(encoding="utf-8").strip())
    if not create:
        raise BackupError(f"Age identity not found: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    identity = x25519.Identity.generate()
    path.write_text(str(identity) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return identity


def _snapshot_db(settings: Settings, destination: Path) -> None:
    source_path = settings.resolve_path(settings.sqlite_path)
    if not source_path.is_file():
        raise BackupError(f"SQLite database not found: {source_path}")
    source = sqlite3.connect(source_path)
    destination_db = sqlite3.connect(destination)
    try:
        source.backup(destination_db)
    finally:
        destination_db.close()
        source.close()


def _iter_raw_files(raw_root: Path) -> list[Path]:
    if not raw_root.is_dir():
        return []
    files: list[Path] = []
    for path in raw_root.rglob("*"):
        if not path.is_file():
            continue
        if "playwright" in path.parts:
            # Browser profiles are large and not part of the raw archive.
            continue
        files.append(path)
    return sorted(files)


def create_backup(settings: Settings) -> bytes:
    """Build an age-encrypted tar backup and return its bytes."""
    identity = _age_identity(settings, create=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="osint-backup-"))
    try:
        db_snapshot = tmp_dir / SQLITE_NAME
        _snapshot_db(settings, db_snapshot)

        raw_root = settings.resolve_path(settings.raw_dir)
        jobs_dir = raw_root.parent / "jobs"
        audit_path = PROJECT_ROOT / "data" / "audit.jsonl"
        key_path = settings.resolve_path(settings.encryption_key_path)

        raw_files = _iter_raw_files(raw_root)
        raw_artifacts = sum(1 for path in raw_files if path.suffix == ".bin")
        manifest: dict[str, Any] = {
            "version": BACKUP_VERSION,
            "created_at": datetime.now(UTC).isoformat(),
            "app": "osint-recon",
            "sqlite_bytes": db_snapshot.stat().st_size,
            "raw_files": raw_artifacts,
            "includes_jobs": jobs_dir.is_dir(),
            "includes_audit": audit_path.is_file(),
            "includes_encryption_key": key_path.is_file(),
        }

        archive_path = tmp_dir / "backup.tar"
        with tarfile.open(archive_path, mode="w") as tar:
            manifest_bytes = json.dumps(manifest, indent=2, sort_keys=True).encode()
            info = tarfile.TarInfo(MANIFEST_NAME)
            info.size = len(manifest_bytes)
            info.mtime = int(datetime.now(UTC).timestamp())
            tar.addfile(info, io.BytesIO(manifest_bytes))
            tar.add(db_snapshot, arcname=SQLITE_NAME)
            if raw_root.is_dir():
                tar.add(raw_root, arcname="raw", recursive=False)
            for path in raw_files:
                tar.add(path, arcname=f"raw/{path.relative_to(raw_root)}")
            if jobs_dir.is_dir():
                tar.add(jobs_dir, arcname="jobs")
            if audit_path.is_file():
                tar.add(audit_path, arcname="audit.jsonl")
            if key_path.is_file():
                tar.add(key_path, arcname="keys/encryption.key")

        payload = pyrage.encrypt(archive_path.read_bytes(), [identity.to_public()])
        return bytes(payload)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _extract(settings: Settings, archive: bytes) -> tuple[dict[str, Any], Path]:
    identity = _age_identity(settings, create=False)
    try:
        plaintext = pyrage.decrypt(archive, [identity])
    except Exception as exc:  # pyrage raises several wrapped errors
        raise BackupError("Backup is not age-encrypted with the active identity") from exc
    tmp_dir = Path(tempfile.mkdtemp(prefix="osint-restore-"))
    try:
        with tarfile.open(fileobj=io.BytesIO(plaintext), mode="r:*") as tar:
            try:
                tar.extractall(path=tmp_dir, filter="data")
            except TypeError:  # Python < 3.12 without extraction filters
                tar.extractall(path=tmp_dir)
        manifest_path = tmp_dir / MANIFEST_NAME
        if not manifest_path.is_file():
            raise BackupError("Backup is missing manifest.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("version") != BACKUP_VERSION:
            raise BackupError(f"Unsupported backup version: {manifest.get('version')}")
        if not (tmp_dir / SQLITE_NAME).is_file():
            raise BackupError("Backup is missing cache.db")
        return manifest, tmp_dir
    except BackupError:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise BackupError(f"Backup archive is malformed: {exc}") from exc


def _checkpoint(db_path: Path) -> None:
    if not db_path.is_file():
        return
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.commit()
    finally:
        conn.close()


async def restore_backup(settings: Settings, archive: bytes, jobs: JobManager) -> dict[str, Any]:
    """Replace the local store with an age-encrypted backup.

    Jobs are stopped and restarted. On failure the previous files are restored.
    """
    manifest, tmp_dir = _extract(settings, archive)
    timestamp = int(time.time())
    db_path = settings.resolve_path(settings.sqlite_path)
    raw_root = settings.resolve_path(settings.raw_dir)
    jobs_dir = raw_root.parent / "jobs"
    audit_path = PROJECT_ROOT / "data" / "audit.jsonl"
    key_path = settings.resolve_path(settings.encryption_key_path)
    pre_root = db_path.parent / f"pre-restore-{timestamp}"

    await jobs.stop()
    _checkpoint(db_path)
    jobs.cache.engine.dispose()

    stashed: list[tuple[Path, Path]] = []  # (new destination, previous location)

    def stash(source: Path) -> None:
        if not source.exists():
            return
        pre_root.mkdir(parents=True, exist_ok=True)
        destination = pre_root / source.name
        source.replace(destination)
        stashed.append((destination, source))

    try:
        stash(db_path)
        for suffix in ("-wal", "-shm"):
            stale = db_path.with_name(db_path.name + suffix)
            if stale.exists():
                stale.unlink()
        shutil.copy2(tmp_dir / SQLITE_NAME, db_path)

        stash(raw_root)
        (tmp_dir / "raw").mkdir(exist_ok=True)
        shutil.copytree(tmp_dir / "raw", raw_root, dirs_exist_ok=True)

        stash(jobs_dir)
        if (tmp_dir / "jobs").is_dir():
            shutil.copytree(tmp_dir / "jobs", jobs_dir)

        stash(audit_path)
        if (tmp_dir / "audit.jsonl").is_file():
            shutil.copy2(tmp_dir / "audit.jsonl", audit_path)

        stash(key_path)
        if (tmp_dir / "keys" / "encryption.key").is_file():
            shutil.copy2(tmp_dir / "keys" / "encryption.key", key_path)
            key_path.chmod(0o600)
            jobs.raw_store.set_key(load_or_create_key(key_path))
        else:
            jobs.raw_store.set_key(None)

        jobs.cache.reopen(settings)
        jobs.start()
        return {
            "ok": True,
            "restored_at": manifest.get("created_at"),
            "raw_files": manifest.get("raw_files", 0),
            "previous_files_kept": str(pre_root),
        }
    except Exception:
        logging.exception("Restore failed; rolling back")
        for destination, source in reversed(stashed):
            if destination.exists():
                if destination.is_dir():
                    shutil.rmtree(destination, ignore_errors=True)
                else:
                    destination.unlink(missing_ok=True)
            if source.exists():
                source.replace(destination)
        for stale in (
            db_path.with_name(db_path.name + "-wal"),
            db_path.with_name(db_path.name + "-shm"),
        ):
            stale.unlink(missing_ok=True)
        try:
            jobs.cache.reopen(settings)
            jobs.start()
        except Exception:
            pass
        shutil.rmtree(pre_root, ignore_errors=True)
        raise BackupError("Restore failed; previous data was restored") from None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
