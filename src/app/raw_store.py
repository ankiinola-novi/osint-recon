"""Raw artifact archive: every provider response is written to disk before parsing."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import Settings
from .crypto import (
    SIDECAR_MAGIC,
    RawEncryptionError,
    decrypt,
    encrypt,
    load_or_create_key,
)


class RawStore:
    """Content-addressed raw store at data/raw/<sha2>/<sha>.bin with .json sidecar.

    When encryption is enabled, .bin and .json are encrypted at rest with a
    key in data/encryption.key (0600). The SHA-256 remains the plaintext hash,
    so replay and artifact lookups are unchanged. Pre-existing plaintext
    artifacts are migrated on startup.
    """

    def __init__(self, settings: Settings) -> None:
        self.root: Path = settings.resolve_path(settings.raw_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.retention_days = settings.raw_retention_days
        self._key: bytes | None = (
            load_or_create_key(settings.resolve_path(settings.encryption_key_path))
            if settings.encrypt_raw
            else None
        )
        if self._key is not None:
            self._migrate_plaintext()

    @property
    def encrypted(self) -> bool:
        return self._key is not None

    def _migrate_plaintext(self) -> None:
        """Re-encrypt any legacy plaintext artifacts/sidecars with the active key."""
        key = self._key
        if key is None:
            return
        for sidecar_path in self.root.glob("*/*.json"):
            raw = sidecar_path.read_bytes()
            if raw.startswith(SIDECAR_MAGIC):
                continue
            try:
                sidecar: dict[str, Any] = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            sha = str(sidecar.get("sha256") or sidecar_path.stem)
            bin_path = self.root / sha[:2] / f"{sha}.bin"
            if not bin_path.is_file():
                continue
            body = bin_path.read_bytes()
            updated = {
                **sidecar,
                "encrypted": True,
                "plaintext_sha256": sha,
                "bytes": len(body),
            }
            bin_path.write_bytes(encrypt(key, body))
            sidecar_path.write_bytes(
                SIDECAR_MAGIC + encrypt(key, json.dumps(updated, default=str).encode())
            )

    def _bin_path(self, sha: str) -> Path:
        return self.root / sha[:2] / f"{sha}.bin"

    def _sidecar_path(self, sha: str) -> Path:
        return self.root / sha[:2] / f"{sha}.json"

    def _read_sidecar_plain(self, sha: str) -> dict[str, Any] | None:
        path = self._sidecar_path(sha)
        if not path.is_file():
            return None
        raw = path.read_bytes()
        if raw.startswith(SIDECAR_MAGIC):
            if self._key is None:
                return None
            try:
                payload = decrypt(self._key, raw[len(SIDECAR_MAGIC) :])
            except RawEncryptionError:
                return None
        else:
            payload = raw
        try:
            loaded = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None
        return loaded if isinstance(loaded, dict) else None

    def _write_sidecar(self, sha: str, sidecar: dict[str, Any]) -> None:
        path = self._sidecar_path(sha)
        if self._key is None:
            path.write_text(json.dumps(sidecar, default=str), encoding="utf-8")
            return
        stored = {**sidecar, "encrypted": True, "plaintext_sha256": sha}
        payload = json.dumps(stored, default=str).encode()
        path.write_bytes(SIDECAR_MAGIC + encrypt(self._key, payload))

    def save(
        self,
        provider: str,
        job_id: str,
        *,
        body: bytes,
        headers: dict[str, Any] | None = None,
        status: int | None = None,
        elapsed_s: float = 0.0,
        url: str = "",
        method: str = "GET",
        error: str | None = None,
    ) -> tuple[str, str, int]:
        """Persist raw bytes and sidecar; return (sha256, relative_path, byte_count)."""
        sha = hashlib.sha256(body).hexdigest()
        folder = self.root / sha[:2]
        folder.mkdir(parents=True, exist_ok=True)
        bin_path = self._bin_path(sha)
        existing = self._read_sidecar_plain(sha)
        if (
            existing is not None
            and bin_path.is_file()
            and existing.get("encrypted", False) == (self._key is not None)
            and existing.get("plaintext_sha256", sha) == sha
            and (
                self._key is None
                or existing.get("cipher_sha256")
                == hashlib.sha256(bin_path.read_bytes()).hexdigest()
            )
        ):
            return sha, str(bin_path.relative_to(self.root.parent.parent)), len(body)

        sidecar: dict[str, Any] = {
            "sha256": sha,
            "provider": provider,
            "job_id": job_id,
            "url": url,
            "method": method,
            "status": status,
            "headers": headers or {},
            "bytes": len(body),
            "elapsed_s": round(elapsed_s, 4),
            "error": error,
            "saved_at": datetime.now(UTC).isoformat(),
        }
        if self._key is None:
            bin_path.write_bytes(body)
            self._write_sidecar(sha, sidecar)
        else:
            bin_path.write_bytes(encrypt(self._key, body))
            sidecar["cipher_sha256"] = hashlib.sha256(bin_path.read_bytes()).hexdigest()
            self._write_sidecar(sha, sidecar)
        return sha, str(bin_path.relative_to(self.root.parent.parent)), len(body)

    def read_bytes(self, sha: str) -> bytes | None:
        bin_path = self._bin_path(sha)
        if not bin_path.is_file():
            return None
        sidecar = self._read_sidecar_plain(sha)
        if sidecar is not None and sidecar.get("encrypted"):
            if self._key is None:
                return None
            try:
                return decrypt(self._key, bin_path.read_bytes())
            except RawEncryptionError:
                return None
        return bin_path.read_bytes()

    def read_sidecar(self, sha: str) -> dict[str, Any] | None:
        return self._read_sidecar_plain(sha)

    def read_text(self, sha: str) -> str | None:
        raw = self.read_bytes(sha)
        return raw.decode("utf-8", errors="replace") if raw is not None else None

    def prune(self, retention_days: int | None = None) -> int:
        """Delete raw artifacts older than retention_days; return count of pairs removed."""
        days = self.retention_days if retention_days is None else retention_days
        cutoff = time.time() - days * 86400
        removed = 0
        for sidecar in self.root.glob("*/*.json"):
            try:
                meta = self._read_sidecar_plain(sidecar.stem)
                saved_at = (
                    datetime.fromisoformat(
                        str(meta.get("saved_at", "")) if meta else ""
                    ).timestamp()
                    if meta
                    else sidecar.stat().st_mtime
                )
            except (ValueError, OSError):
                saved_at = sidecar.stat().st_mtime
            if saved_at >= cutoff:
                continue
            sha = sidecar.stem
            sidecar.unlink(missing_ok=True)
            self._bin_path(sha).unlink(missing_ok=True)
            removed += 1
        return removed

    def set_key(self, key: bytes | None) -> None:
        """Swap the active key (used after restore) and migrate if needed."""
        self._key = key
        if key is not None:
            self._migrate_plaintext()
