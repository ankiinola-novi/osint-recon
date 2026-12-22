"""
Provider: sourcegraph

Data source: Sourcegraph public streaming code search API
(https://sourcegraph.com/.api/search/stream?q=context:global+<email>).

Terms / licensing: Public code search service; polite low-volume use, no documented SLA.
Rate limits: 1 req/s, 8s timeout.

Confidence rationale: Literal address in indexed public repositories (0.60, 180d half-life).
Snippets are masked for obvious secrets before being stored or shown.
"""

from __future__ import annotations

from typing import Any

from app.models import FieldResult

from ._engines import HttpJsonProvider, safe_json
from .base_provider import ProviderContext
from .grep_app import mask_secrets


class SourcegraphProvider(HttpJsonProvider):
    """Public Sourcegraph code search for the literal address."""

    name = "sourcegraph"
    kind = "email"
    tier = "tier2"
    weight = 60
    reliability = 0.60
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 180.0
    timeout_kind = "default"
    url_template = "https://sourcegraph.com/.api/search/stream?q=context:global+{value}&v=V3"
    declared_fields = frozenset({"code_hits"})

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        hits: list[dict[str, Any]] = []
        for line in body.decode("utf-8", errors="replace").splitlines():
            if not line.startswith("data:"):
                continue
            data = safe_json(line[5:])
            if not isinstance(data, dict):
                continue
            for match in data.get("results") or []:
                if not isinstance(match, dict):
                    continue
                repo = match.get("repository") or ""
                path = match.get("path") or ""
                snippet = mask_secrets(
                    str(match.get("lineMatches") or match.get("snippet") or "")[:400]
                )
                hits.append({"source": self.name, "repo": repo, "path": path, "snippet": snippet})
            if len(hits) >= 20:
                break
        return [self.make_field("code_hits", hits, 60, artifact_sha256=sha)]
