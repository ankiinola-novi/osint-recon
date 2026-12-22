"""
Provider: grep_app

Data source: grep.app public code search API (https://grep.app/api/search?q=<email>).

Terms / licensing: Public code search index; no documented SLA, polite low-volume use.
Rate limits: 1 req/s, 8s timeout.

Confidence rationale: Literal address in public source/config files is strong corroboration
of account/identity linkage (0.60, 180d half-life); obvious secrets in snippets are masked
before storage or export.
"""

from __future__ import annotations

import re
from typing import Any

from app.models import FieldResult

from ._engines import HttpJsonProvider, safe_json
from .base_provider import ProviderContext

SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|token|password|secret)\s*[:=]\s*['\"]?([A-Za-z0-9_\-]{8,})"
)


def mask_secrets(snippet: str) -> str:
    """Mask obvious credential values inside code snippets."""
    return SECRET_RE.sub(lambda m: f"{m.group(1)}=[masked]", snippet)


class GrepAppProvider(HttpJsonProvider):
    """Public code search for the literal address."""

    name = "grep_app"
    kind = "email"
    tier = "tier2"
    weight = 60
    reliability = 0.60
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 180.0
    timeout_kind = "default"
    url_template = "https://grep.app/api/search?q={value}"
    declared_fields = frozenset({"code_hits"})

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        data = safe_json(body)
        hits_raw = (data.get("hits") or {}).get("hits", []) if isinstance(data, dict) else []
        hits: list[dict[str, Any]] = []
        for item in hits_raw[:20]:
            if not isinstance(item, dict):
                continue
            repo = ((item.get("repo") or {}).get("raw")) or ""
            path = item.get("path") or ""
            content_obj = item.get("content")
            snippet = (
                content_obj.get("snippet", "")
                if isinstance(content_obj, dict)
                else str(content_obj or "")
            )
            content = mask_secrets(str(snippet))
            hits.append({"source": self.name, "repo": repo, "path": path, "snippet": content})
        return [self.make_field("code_hits", hits, 60, artifact_sha256=sha)]
