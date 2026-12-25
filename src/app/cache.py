"""SQLite (SQLModel) provider cache with WAL mode and per-provider TTLs."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from sqlalchemy import delete, event
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine, select

from .config import Settings
from .models import CacheEntry, FieldResult


def _hash_input(normalized_input: str) -> str:
    """Hash the normalized identifier so the cache table stores no raw PII."""
    return hashlib.sha256(normalized_input.encode("utf-8")).hexdigest()


def _create_engine(settings: Settings) -> Engine:
    db_path: Path = settings.resolve_path(settings.sqlite_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()

    return engine


class CacheStore:
    """Persistent cache of provider FieldResults keyed by (provider, input)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.engine = _create_engine(settings)
        SQLModel.metadata.create_all(self.engine)
        self._migrate_columns()

    def reopen(self, settings: Settings) -> None:
        """Recreate the engine after a restore replaced the database file."""
        self.settings = settings
        self.engine.dispose()
        self.engine = _create_engine(settings)
        SQLModel.metadata.create_all(self.engine)
        self._migrate_columns()

    def prune_expired(self) -> int:
        """Delete cache rows past their TTL; return the number removed."""
        with self.engine.begin() as conn:
            result = conn.execute(
                delete(CacheEntry).where(
                    CacheEntry.expires_at <= time.time()  # type: ignore[arg-type]
                )
            )
            return int(result.rowcount or 0)

    def _migrate_columns(self) -> None:
        """Add newly introduced columns to databases created by earlier versions."""
        with self.engine.begin() as conn:
            existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(job)")}
            if "no_cache" not in existing:
                conn.exec_driver_sql(
                    "ALTER TABLE job ADD COLUMN no_cache BOOLEAN NOT NULL DEFAULT 0"
                )

    def get(self, provider: str, normalized_input: str) -> list[FieldResult] | None:
        """Return cached fields (marked from_cache) or None on miss/expiry."""
        key = _hash_input(normalized_input)
        with Session(self.engine) as session:
            row = session.exec(
                select(CacheEntry).where(
                    CacheEntry.provider == provider,
                    CacheEntry.input_hash == key,
                )
            ).first()
            if row is None:
                return None
            if row.expires_at <= time.time():
                session.delete(row)
                session.commit()
                return None
            payload = json.loads(row.payload_json)
            fields: list[FieldResult] = [
                FieldResult.model_validate(item) for item in payload["fields"]
            ]
            for field in fields:
                field.from_cache = True
            return fields

    def set(
        self,
        provider: str,
        normalized_input: str,
        fields: list[FieldResult],
        ttl_days: float,
    ) -> None:
        """Upsert provider output with a TTL in days."""
        key = _hash_input(normalized_input)
        now = time.time()
        payload_json = json.dumps({"fields": [field.model_dump(mode="json") for field in fields]})
        with Session(self.engine) as session:
            row = session.exec(
                select(CacheEntry).where(
                    CacheEntry.provider == provider,
                    CacheEntry.input_hash == key,
                )
            ).first()
            if row is None:
                session.add(
                    CacheEntry(
                        provider=provider,
                        input_hash=key,
                        payload_json=payload_json,
                        created_at=now,
                        expires_at=now + ttl_days * 86400,
                    )
                )
            else:
                row.payload_json = payload_json
                row.created_at = now
                row.expires_at = now + ttl_days * 86400
            session.commit()

    def clear(self) -> int:
        """Delete all cached provider results; return number of deleted rows."""
        with Session(self.engine) as session:
            result = session.exec(delete(CacheEntry))
            session.commit()
            return int(result.rowcount or 0)
