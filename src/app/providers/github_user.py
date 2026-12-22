"""
Provider: github_user

Data source: GitHub noreply address pattern (<id>+<username>@users.noreply.github.com)
and the public users API (https://api.github.com/users/<username>).

Terms / licensing: GitHub REST API Terms of Service; polite low-volume lookups.
Rate limits: 60 req/hour unauthenticated, 5000 req/hour with GITHUB_TOKEN; 8s timeout.

Confidence rationale: Deterministic mapping from a GitHub noreply address to the account
username (0.90, 180d half-life); profile name is self-declared and kept as a name candidate.
"""

from __future__ import annotations

import re
from typing import Any

from app.models import FieldResult

from ._engines import HttpJsonProvider, safe_json
from .base_provider import ProviderContext

NOREPLY_RE = re.compile(r"^(\d+)\+([a-zA-Z0-9-]+)@users\.noreply\.github\.com$")


class GithubUserProvider(HttpJsonProvider):
    """Resolve GitHub noreply emails directly to usernames."""

    name = "github_user"
    kind = "email"
    tier = "tier2"
    weight = 90
    reliability = 0.90
    cost_class = "free_tier"
    cost_units = 0.0
    network = True
    half_life_days = 180.0
    timeout_kind = "default"
    headers = {"Accept": "application/vnd.github+json"}
    declared_fields = frozenset({"github_username", "github_user", "name_candidates"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        match = NOREPLY_RE.match(ctx.normalized_input)
        if not match:
            return []
        username = match.group(2)
        token = self.settings.key_for_env("GITHUB_TOKEN")
        headers = {**self.headers, **({"Authorization": f"Bearer {token}"} if token else {})}
        if ctx.http_client is None or ctx.artifact_sha256:
            if ctx.artifact_sha256:
                return await self.parse_artifact(ctx, ctx.artifact_sha256)
            return []
        import time

        from app.http_client import fetch

        url = f"https://api.github.com/users/{username}"
        started = time.monotonic()
        resp = await fetch(
            ctx.http_client, url, headers=headers, timeout=self.settings.timeout_for()
        )
        sha = self.capture(
            ctx,
            body=resp.content,
            headers=dict(resp.headers),
            status=resp.status_code,
            elapsed_s=time.monotonic() - started,
            url=url,
        )
        return self.parse_response(ctx, resp.status_code, resp.content, sha)

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        match = NOREPLY_RE.match(ctx.normalized_input)
        username = match.group(2) if match else None
        data = safe_json(body)
        profile: dict[str, Any] = (
            {"username": username} if isinstance(data, dict) and status == 200 else {}
        )
        if isinstance(data, dict) and status == 200:
            profile.update(
                {
                    "name": data.get("name"),
                    "company": data.get("company"),
                    "blog": data.get("blog"),
                    "location": data.get("location"),
                    "bio": data.get("bio"),
                    "public_repos": data.get("public_repos"),
                    "created_at": data.get("created_at"),
                    "html_url": data.get("html_url"),
                }
            )
        fields = [
            self.make_field("github_username", username, 90, artifact_sha256=sha),
            self.make_field("github_user", profile, 85, artifact_sha256=sha),
        ]
        if profile.get("name"):
            fields.append(
                self.make_field("name_candidates", [profile["name"]], 80, artifact_sha256=sha)
            )
        return fields
