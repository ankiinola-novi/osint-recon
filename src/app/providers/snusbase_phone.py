"""
Provider: snusbase_phone

Data source: Snusbase breach lookup API (api.snusbase.com).

Terms / licensing: Paid API; key required; Snusbase terms apply.

Rate limits: Paid quota; 20 cost units; 8s timeout.

Confidence rationale: Breach records reliability 0.80, 365d half-life; secrets redacted by default.
"""

from app.models import FieldResult

from ._engines import BreachApiProvider
from .base_provider import ProviderContext


class SnusbasePhoneProvider(BreachApiProvider):
    """snusbase_phone paid breach lookup (opt-in via tier4)."""

    name = "snusbase_phone"
    kind = "phone"
    tier = "tier4"
    weight = 75
    reliability = 0.8
    cost_class = "paid"
    cost_units = 3.0
    requires_key = True
    key_env = "SNUSBASE_KEY"
    network = True
    half_life_days = 365.0
    half_life_bucket = "breach"
    url_template = "https://api.example.invalid/snusbase_phone?q={digits}"
    declared_fields = frozenset({"breach_hits"})

    def build_url(self, ctx: ProviderContext) -> str:
        key = self.settings.key_for_env(self.key_env) or ""
        return ENDPOINTS[self.name].format(
            digits=__import__("re").sub(r"\D", "", ctx.normalized_input), key=key
        )

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        if not self.settings.key_for_env(self.key_env):
            raise RuntimeError("Missing API key SNUSBASE_KEY")
        return await super().run(ctx)


ENDPOINTS = {
    "dehashed_phone": "https://api.dehashed.com/search?query=phone:{digits}&api_key={key}",
    "snusbase_phone": "https://api.snusbase.com/data/search?term={digits}",
    "leakcheck_phone": "https://leakcheck.io/api/v2/query/{digits}?key={key}",
    "breachdirectory_phone": "https://api.breachdirectory.org/v1/phone/{digits}?key={key}",
}
