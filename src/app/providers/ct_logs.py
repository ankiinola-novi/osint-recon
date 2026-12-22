"""
Provider: ct_logs

Data source: crt.sh Certificate Transparency logs (https://crt.sh/?q=<email>&output=json)
for S/MIME and client certificates, plus domain query for subdomain context.

Terms / licensing: Public CT log aggregator; no API key, respect rate limits (2 queries/run).
Rate limits: 8s timeout, max 2 requests per execution.

Confidence rationale: Certificate serial/common-name entries are public cryptographic
records (0.75, 365d half-life); domain subdomains are context only, not identity claims.
"""

from __future__ import annotations

from typing import Any

from app.models import FieldResult

from ._engines import HttpJsonProvider, safe_json
from .base_provider import ProviderContext


class CtLogsProvider(HttpJsonProvider):
    """Certificate Transparency search for email and domain."""

    name = "ct_logs"
    kind = "email"
    tier = "tier2"
    weight = 75
    reliability = 0.75
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 365.0
    timeout_kind = "default"
    url_template = "https://crt.sh/?q={value}&output=json"
    declared_fields = frozenset({"ct_logs", "ct_subdomains"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        if ctx.artifact_sha256:
            return await self.parse_artifact(ctx, ctx.artifact_sha256)
        out: list[FieldResult] = []
        for value in (ctx.normalized_input, ctx.domain or ""):
            if not value:
                continue
            url = self.url_template.format(value=value)
            status, body, sha = await self.fetch_artifact(ctx, url)
            out.extend(self.parse_response(ctx, status, body, sha))
        return out

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        data = safe_json(body)
        if not isinstance(data, list):
            return []
        entries: list[dict[str, Any]] = []
        subdomains: set[str] = set()
        for row in data[:50]:
            if not isinstance(row, dict):
                continue
            name_value = str(row.get("name_value") or "")
            for line in name_value.splitlines():
                line = line.strip()
                if not line:
                    continue
                if "@" in line or "email" in str(row.get("common_name", "")).lower():
                    entries.append(
                        {
                            "common_name": row.get("common_name"),
                            "name_value": line,
                            "issuer_name": row.get("issuer_name"),
                            "not_before": row.get("not_before"),
                            "not_after": row.get("not_after"),
                        }
                    )
                elif ctx.domain and line.endswith("." + ctx.domain):
                    subdomains.add(line)
        return [
            self.make_field("ct_logs", entries[:25], 75, artifact_sha256=sha),
            self.make_field("ct_subdomains", sorted(subdomains)[:50], 65, artifact_sha256=sha),
        ]
