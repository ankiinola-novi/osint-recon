"""
Provider: wkd

Data source: Web Key Directory (RFC 9080) direct and advanced method endpoints:
https://<domain>/.well-known/openpgpkey/hu/<zbase32-sha1-localpart> and
https://openpgpkey.<domain>/.well-known/openpgpkey/<domain>/hu/<hash>.

Terms / licensing: Open IETF standard; publicly served key directory, no API terms.
Rate limits: 2 requests per run, 8s timeout.

Confidence rationale: Cryptographic key publication at a deterministic domain-controlled
path (0.90, 365d half-life). Marked experimental because zbase32 hashing is fiddly and
server implementations vary; unit-tested against known RFC vectors.
"""

from __future__ import annotations

from app.models import FieldResult
from app.wkd_utils import wkd_hash

from ._engines import HttpJsonProvider
from .base_provider import ProviderContext


class WkdProvider(HttpJsonProvider):
    """Web Key Directory lookup for public OpenPGP keys."""

    name = "wkd"
    kind = "email"
    tier = "tier1"
    weight = 90
    reliability = 0.90
    cost_class = "free"
    cost_units = 0.0
    network = True
    experimental = True
    half_life_days = 365.0
    timeout_kind = "default"
    declared_fields = frozenset({"wkd"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        if ctx.artifact_sha256:
            return await self.parse_artifact(ctx, ctx.artifact_sha256)
        local = ctx.local_part or ""
        domain = ctx.domain or ""
        hashed = wkd_hash(local)
        urls = [
            f"https://openpgpkey.{domain}/.well-known/openpgpkey/{domain}/hu/{hashed}?l={local}",
            f"https://{domain}/.well-known/openpgpkey/hu/{hashed}?l={local}",
        ]
        for url in urls:
            status, body, sha = await self.fetch_artifact(ctx, url)
            parsed = self.parse_response(ctx, status, body, sha)
            if parsed and parsed[0].value and parsed[0].value.get("found"):
                return parsed
        return [self.make_field("wkd", {"found": False, "hu_hash": hashed}, 0)]

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        found = status == 200 and len(body) > 0
        hashed = wkd_hash(ctx.local_part or "")
        return [
            self.make_field(
                "wkd",
                {"found": found, "hu_hash": hashed, "bytes": len(body) if found else 0},
                90 if found else 0,
                artifact_sha256=sha,
            )
        ]
