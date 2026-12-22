"""
Provider: pgp_keys

Data source: keys.openpgp.org/vks/v1/by-email/<email> and
keyserver.ubuntu.com/pks/lookup?op=get&search=<email> (public PGP key servers).

Terms / licensing: Public HKP/VKS key directories; no authentication required for lookup.
Rate limits: Polite low-volume queries, 8s timeout per request.

Confidence rationale: Self-signed OpenPGP UIDs and key metadata are cryptographically
attributable to the key holder (0.90, 365d half-life); UIDs often carry a real name.
Plaintext key material is archived to the raw store, not exported in reports.
"""

from __future__ import annotations

import re
from typing import Any

from app.models import FieldResult

from ._engines import HttpJsonProvider, safe_json
from .base_provider import ProviderContext

KEY_ID_RE = re.compile(r"(?:[0-9A-Fa-f]{8}){1,5}")
CREATED_RE = re.compile(r"creationDate.*?(\d{4}-\d{2}-\d{2})", re.I)


class PgpKeysProvider(HttpJsonProvider):
    """Public OpenPGP key discovery with UID extraction."""

    name = "pgp_keys"
    kind = "email"
    tier = "tier1"
    weight = 90
    reliability = 0.90
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 365.0
    timeout_kind = "default"
    url_template = "https://keys.openpgp.org/vks/v1/by-email/{value}"
    declared_fields = frozenset({"pgp", "pgp_uids", "pgp_key_ids", "name_candidates"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        if ctx.artifact_sha256:
            return await self.parse_artifact(ctx, ctx.artifact_sha256)
        results: list[FieldResult] = []
        for url in (
            f"https://keys.openpgp.org/vks/v1/by-email/{ctx.normalized_input}",
            f"https://keyserver.ubuntu.com/pks/lookup?op=get&search={ctx.normalized_input}",
        ):
            status, body, sha = await self.fetch_artifact(ctx, url)
            parsed = self.parse_response(ctx, status, body, sha)
            if parsed and parsed[0].value:
                results.extend(parsed)
                break
        return results or [self.make_field("pgp", {"found": False}, 0)]

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        if status >= 400 or not body:
            return []
        data = safe_json(body)
        key_info: dict[str, Any] = {"found": False}
        if isinstance(data, dict):
            uids = [str(u.get("value", "")) for u in data.get("userIDs", []) if isinstance(u, dict)]
            key_info = {
                "found": bool(uids or data.get("keyID")),
                "key_id": data.get("keyID"),
                "fingerprint": data.get("fingerprint"),
                "algorithm": data.get("publicKeyAlgo"),
                "creation_date": data.get("creationDate"),
                "uids": uids,
            }
        else:
            armored = body.decode("utf-8", errors="replace")
            uids = [clean for clean in re.findall(r"UID.*?<([^>]+)>", armored)]
            key_ids = KEY_ID_RE.findall(armored)[:4]
            created = CREATED_RE.search(armored)
            key_info = {
                "found": bool(uids or key_ids),
                "key_ids": key_ids,
                "creation_date": created.group(1) if created else None,
                "uids": uids,
            }
        if not key_info["found"]:
            return []
        names = [re.split(r"\s*<", u)[0].strip() for u in key_info.get("uids", []) if u]
        return [
            self.make_field("pgp", key_info, 90, artifact_sha256=sha),
            self.make_field("pgp_uids", key_info.get("uids", []), 90, artifact_sha256=sha),
            self.make_field(
                "pgp_key_ids",
                key_info.get("key_ids", [key_info.get("key_id")] if key_info.get("key_id") else []),
                90,
                artifact_sha256=sha,
            ),
            self.make_field("name_candidates", [n for n in names if n], 80, artifact_sha256=sha),
        ]
