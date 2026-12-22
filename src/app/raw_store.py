"""Raw artifact archive: every provider response is written to disk before parsing."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import Settings


class RawStore:
    """Content-addressed raw store at data/raw/<sha2>/<sha>.bin with .json sidecar."""

    def __init__(self, settings: Settings) -> None:
        self.root: Path = settings.resolve_path(settings.raw_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.retention_days = settings.raw_retention_days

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
        bin_path = folder / f"{sha}.bin"
        sidecar_path = folder / f"{sha}.json"
        if not bin_path.exists():
            bin_path.write_bytes(body)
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
        sidecar_path.write_text(json.dumps(sidecar, default=str), encoding="utf-8")
        return sha, str(bin_path.relative_to(self.root.parent.parent)), len(body)

    def read_bytes(self, sha: str) -> bytes | None:
        path = self.root / sha[:2] / f"{sha}.bin"
        return path.read_bytes() if path.is_file() else None

    def read_sidecar(self, sha: str) -> dict[str, Any] | None:
        path = self.root / sha[:2] / f"{sha}.json"
        if not path.is_file():
            return None
        loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return loaded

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
                saved_at = datetime.fromisoformat(
                    str(json.loads(sidecar.read_text(encoding="utf-8")).get("saved_at", ""))
                ).timestamp()
            except (ValueError, OSError, json.JSONDecodeError):
                saved_at = sidecar.stat().st_mtime
            if saved_at >= cutoff:
                continue
            sidecar.unlink(missing_ok=True)
            sidecar.with_suffix(".bin").unlink(missing_ok=True)
            removed += 1
        return removed


_RAW_STORE: RawStore | None = None


def get_raw_store(settings: Settings) -> RawStore:
    """Return a process-wide RawStore initialized for the active settings."""
    global _RAW_STORE
    if _RAW_STORE is None:
        _RAW_STORE = RawStore(settings)
    return _RAW_STORE
