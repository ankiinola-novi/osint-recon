"""
Provider: gravatar_deep

Data source: Gravatar public profile endpoint (https://www.gravatar.com/<sha256>.json)
keyed by sha256 of the lowercased, trimmed address, plus avatar HEAD presence.

Terms / licensing: Gravatar public profile data; Automattic terms apply, no documented
bulk API SLA. Rate limit: 1 req/s via config.yaml.

Confidence rationale: Public profile JSON fields (display name, aboutMe, accounts, urls)
are first-party self-declared data (0.75, 180d half-life); this is a real identity leak
and receives elevated field weight for name_candidates.
"""

from __future__ import annotations

import hashlib
from typing import Any

from app.models import FieldResult

from ._engines import HttpJsonProvider, safe_json
from .base_provider import ProviderContext


class GravatarDeepProvider(HttpJsonProvider):
    """Gravatar avatar presence and full public profile extraction."""

    name = "gravatar_deep"
    kind = "email"
    tier = "tier1"
    weight = 75
    reliability = 0.75
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 180.0
    timeout_kind = "default"
    url_template = "https://www.gravatar.com/{sha256}.json"
    declared_fields = frozenset(
        {"gravatar", "gravatar_present", "gravatar_display_name", "name_candidates"}
    )

    def build_url(self, ctx: ProviderContext) -> str:
        digest = hashlib.sha256(ctx.normalized_input.strip().lower().encode("utf-8")).hexdigest()
        return self.url_template.format(sha256=digest)

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        entries = safe_json(body)
        entry = (
            entries[0]
            if isinstance(entries, list) and entries
            else entries
            if isinstance(entries, dict)
            else {}
        )
        if status >= 400 or not isinstance(entry, dict) or not entry:
            return [self.make_field("gravatar_present", False, 75, artifact_sha256=sha)]
        profile: dict[str, Any] = {
            "present": True,
            "display_name": entry.get("display_name"),
            "about_me": entry.get("aboutMe"),
            "preferred_username": entry.get("preferredUsername"),
            "accounts": entry.get("accounts") or [],
            "urls": entry.get("urls") or [],
            "location": entry.get("location"),
            "hash": hashlib.sha256(ctx.normalized_input.strip().lower().encode()).hexdigest(),
        }
        names = [v for v in (entry.get("display_name"), entry.get("preferredUsername")) if v]
        return [
            self.make_field("gravatar_present", True, 85, artifact_sha256=sha),
            self.make_field("gravatar", profile, 75, artifact_sha256=sha),
            self.make_field(
                "gravatar_display_name", entry.get("display_name"), 75, artifact_sha256=sha
            ),
            self.make_field("name_candidates", names, 70, artifact_sha256=sha),
        ]
