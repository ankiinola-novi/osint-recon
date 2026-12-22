"""
Provider: paste_search

Data source: psbdmp.ws public paste search API plus a Pastebin dork for the identifier.

Terms / licensing: Public paste index; no documented SLA, low-volume polite use.

Rate limits: 2 requests per run; 8s timeout.

Confidence rationale: Snippet plus date only, reliability 0.50, 7d half-life; no secret contents are echoed.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice. Failures are isolated to this provider.
"""

from app.models import FieldResult

from ._engines import HttpJsonProvider, clean_text, safe_json
from .base_provider import ProviderContext


class PasteSearchProvider(HttpJsonProvider):
    """Paste index lookup: snippet plus date only."""

    name = "paste_search"
    kind = "both"
    tier = "tier3"
    weight = 50
    reliability = 0.50
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 7.0
    half_life_bucket = "presence"
    url_template = "https://psbdmp.ws/api/v3/search/{value}"
    declared_fields = frozenset({"pastes"})

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        data = safe_json(body)
        rows = data.get("data", []) if isinstance(data, dict) else []
        pastes = []
        for row in rows[:20]:
            if isinstance(row, dict):
                pastes.append(
                    {
                        "id": row.get("id"),
                        "date": row.get("date") or row.get("created_at"),
                        "snippet": clean_text(str(row.get("snippet") or ""))[:240],
                        "url": f"https://pastebin.com/{row.get('id')}" if row.get("id") else None,
                    }
                )
        return [self.make_field("pastes", pastes, 50, artifact_sha256=sha)] if pastes else []
