"""Base contract for all OSINT provider plugins (extended, interface preserved)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

import httpx
from phonenumbers import PhoneNumber

from app.models import FieldResult

if TYPE_CHECKING:
    from app.config import Settings
    from app.raw_store import RawStore

Tier = Literal["static", "tier1", "tier2", "tier3", "tier4"]


@dataclass
class ProviderContext:
    """Normalized input and shared runtime resources passed to every provider."""

    normalized_input: str
    config: Settings
    e164: str | None = None
    parsed_phone: PhoneNumber | None = None
    normalized_email: str | None = None
    domain: str | None = None
    local_part: str | None = None
    formats: dict[str, str] = field(default_factory=dict)
    http_client: httpx.AsyncClient | None = None
    raw_store: RawStore | None = None
    job_id: str | None = None
    reveal_secrets: bool = False
    artifact_sha256: str | None = None
    no_cache: bool = False
    proxy_url: str | None = None
    playwright_factory: Any = None


class BaseProvider(ABC):
    """All providers subclass this. Plain class attributes describe capabilities."""

    settings: Settings
    name: str = ""
    kind: Literal["phone", "email", "both"] = "both"
    tier: Tier = "static"
    requires_key: bool = False
    key_env: str | None = None
    weight: int = 50
    cost_class: Literal["free", "free_tier", "paid"] = "free"
    cost_units: float = 0.0
    reliability: float = 0.6
    field_weights: dict[str, float] = {}
    half_life_days: float = 180.0
    half_life_bucket: str = "identity"
    network: bool = False
    scrape: bool = False
    experimental: bool = False
    proxy_ok: bool = False
    uses_playwright: bool = False
    timeout_kind: str = "default"
    enabled_by_default: bool = True
    declared_fields: frozenset[str] = frozenset()
    ttl_days: float | None = None

    def bind(self, ctx: ProviderContext) -> None:
        """Bind runtime settings before executing a provider."""
        self.settings = ctx.config

    @abstractmethod
    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        """Return per-field provenance results for the normalized input in ``ctx``."""
        raise NotImplementedError

    async def parse_artifact(self, ctx: ProviderContext, sha: str) -> list[FieldResult]:
        """Parse a previously archived raw artifact without any network access."""
        raise NotImplementedError(f"{self.name} does not implement parse_artifact")

    def capture(
        self,
        ctx: ProviderContext,
        *,
        body: bytes,
        headers: dict[str, Any] | None = None,
        status: int | None = None,
        elapsed_s: float = 0.0,
        url: str = "",
        method: str = "GET",
        error: str | None = None,
    ) -> str | None:
        """Write the full raw response to disk before parsing; return its SHA-256."""
        if ctx.raw_store is None or ctx.job_id is None:
            return None
        sha, _, _ = ctx.raw_store.save(
            self.name,
            ctx.job_id,
            body=body,
            headers=headers,
            status=status,
            elapsed_s=elapsed_s,
            url=url,
            method=method,
            error=error,
        )
        ctx.artifact_sha256 = sha
        return sha

    def make_field(
        self,
        key: str,
        value: object,
        confidence: int,
        *,
        from_cache: bool = False,
        artifact_sha256: str | None = None,
        half_life_days: float | None = None,
        reliability: float | None = None,
        weight: float | None = None,
        sensitive: bool = False,
    ) -> FieldResult:
        """Construct a FieldResult attributed to this provider with scoring metadata."""
        return FieldResult(
            key=key,
            value=value,
            confidence=confidence,
            source=self.name,
            from_cache=from_cache,
            artifact_sha256=artifact_sha256,
            half_life_days=half_life_days if half_life_days is not None else self.half_life_days,
            reliability=reliability,
            weight=float(weight if weight is not None else self.field_weights.get(key, 1.0)),
            sensitive=sensitive,
        )

    def redact_secrets(self, value: Any, reveal: bool = False) -> Any:
        """Truncate/hash secret-like strings unless explicitly revealed."""
        if reveal or not isinstance(value, str) or not value:
            return value
        return f"[redacted sha256:{__import__('hashlib').sha256(value.encode()).hexdigest()[:16]}]"
