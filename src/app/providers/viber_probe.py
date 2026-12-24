"""
Provider: viber_probe

Data source: Viber public deep-link landing page.

Terms / licensing: Public Viber web page; no API terms, low-volume use.

Rate limits: 1 req/s; 8s timeout.

Confidence rationale: Registration signal reliability 0.70, 7d half-life; negative results are
ambiguous.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice.
Failures are isolated to this provider.
"""

from app.models import FieldResult

from ._engines import HttpJsonProvider, clean_text
from .base_provider import ProviderContext


class ViberProbeProvider(HttpJsonProvider):
    """viber_probe deep-link landing-page probe."""

    name = "viber_probe"
    kind = "phone"
    tier = "tier1"
    weight = 70
    reliability = 0.70
    cost_class = "free"
    cost_units = 0.0
    network = True
    experimental = True
    half_life_days = 7.0
    half_life_bucket = "presence"
    timeout_kind = "default"
    url_template = "https://www.viber.com/en/m/{digits}"
    declared_fields = frozenset({"viber"})

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        text = clean_text(body.decode("utf-8", errors="replace")).lower()
        registered = (
            status == 200
            and ("viber" in text)
            and not any(t in text for t in ("not registered", "invalid number", "number not found"))
        )
        return [
            self.make_field(
                "viber",
                {"registered": registered, "status": status},
                60 if registered else 0,
                artifact_sha256=sha,
            )
        ]
