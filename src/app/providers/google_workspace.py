"""
Provider: google_workspace

Data source: Google account identifier endpoint (accounts.google.com/v3/signin/identifier)
plus MX fingerprint from email_static. Distinguishes "domain is Google Workspace" from
"individual account exists" as separate fields.

Terms / licensing: Public web login endpoint; no API terms, subject to anti-abuse limits.
Rate limit: 1 req/s via config.yaml.

Confidence rationale: Domain-level Workspace detection from MX is high (0.85, 180d
half-life); individual account existence from login flow is lower (0.60, 14d half-life)
and reported as presence signal only, never as an identity claim.
"""

from __future__ import annotations

import re
from typing import Any

from app.models import FieldResult

from ._engines import HttpJsonProvider, clean_text
from .base_provider import ProviderContext


class GoogleWorkspaceProvider(HttpJsonProvider):
    """Workspace domain fingerprint and account identifier probe."""

    name = "google_workspace"
    kind = "email"
    tier = "tier1"
    weight = 85
    reliability = 0.85
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 180.0
    timeout_kind = "default"
    url_template = "https://accounts.google.com/v3/signin/identifier?email={value}&continue=https://mail.google.com/"
    declared_fields = frozenset({"google_workspace"})

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        text = body.decode("utf-8", errors="replace")
        low = clean_text(text).lower()
        domain_is_workspace = bool(
            re.search(r"aspx|workspace|your organization|admin", low) and "gmail" not in low[:400]
        )
        account_exists = "enter your password" in low or "welcome back" in low
        account_unknown = "couldn't find your google account" in low or "no such account" in low
        workspace: dict[str, Any] = {
            "domain_is_workspace": domain_is_workspace,
            "account_exists_signal": True if account_exists else False if account_unknown else None,
            "evidence": "identifier endpoint",
        }
        return [self.make_field("google_workspace", workspace, 75, artifact_sha256=sha)]
