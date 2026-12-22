"""
Provider: numverify

Data source: NumVerify phone validation API (apilayer.com/numverify), free tier.

Terms / licensing: Commercial free tier (1000 req/month); NUMVERIFY_KEY required; API terms apply.

Rate limits: 1 req/s via config.yaml; 8s timeout.

Confidence rationale: Corroboration only — reliability capped at 0.60, 30d half-life.
Never overrides libphonenumber or HLR carrier data.
"""

from __future__ import annotations

from app.models import FieldResult

from ._engines import GenericJsonFieldProvider
from .base_provider import ProviderContext


class NumverifyProvider(GenericJsonFieldProvider):
    """NumVerify corroboration (carrier, line type, location)."""

    name = "numverify"
    kind = "phone"
    tier = "tier1"
    weight = 60
    reliability = 0.60
    cost_class = "free_tier"
    cost_units = 0.0
    requires_key = True
    key_env = "NUMVERIFY_KEY"
    network = True
    half_life_days = 30.0
    half_life_bucket = "presence"
    timeout_kind = "default"
    url_template = "https://api.numverify.com/v1/validate?number={e164}"
    field_map = {
        "carrier": "carrier",
        "line_type": "line_type",
        "region_name": "location",
        "valid": "valid",
        "country_code": "country_code",
    }
    emit_confidence = 60
    wrap_key = None
    declared_fields = frozenset({"carrier", "line_type", "region_name", "valid", "country_code"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        key = self.settings.key_for_env(self.key_env)
        if not key:
            raise RuntimeError("Missing API key NUMVERIFY_KEY")
        self.url_template = (
            f"https://api.numverify.com/v1/validate?number={{e164}}&access_key={key}"
        )
        return await super().run(ctx)
