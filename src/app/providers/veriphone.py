"""
Provider: veriphone

Data source: Veriphone phone verification API (veriphone.io), free tier.

Terms / licensing: Commercial free tier (250 req/month); VERIPHONE_KEY required; API terms apply.

Rate limits: 1 req/s via config.yaml; 8s timeout.

Confidence rationale: Corroboration only — reliability capped at 0.60, 30d half-life.
"""

from __future__ import annotations

from app.models import FieldResult

from ._engines import GenericJsonFieldProvider
from .base_provider import ProviderContext


class VeriphoneProvider(GenericJsonFieldProvider):
    """Veriphone corroboration (carrier, line type)."""

    name = "veriphone"
    kind = "phone"
    tier = "tier1"
    weight = 60
    reliability = 0.60
    cost_class = "free_tier"
    cost_units = 0.0
    requires_key = True
    key_env = "VERIPHONE_KEY"
    network = True
    half_life_days = 30.0
    half_life_bucket = "presence"
    timeout_kind = "default"
    url_template = "https://api.veriphone.io/v2/verify?phone={e164}"
    field_map = {
        "carrier": "carrier",
        "line_type": "phone_type",
        "valid": "phone_valid",
        "country_code": "country_prefix",
    }
    emit_confidence = 60
    wrap_key = None
    declared_fields = frozenset({"carrier", "line_type", "valid", "country_code"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        key = self.settings.key_for_env(self.key_env)
        if not key:
            raise RuntimeError("Missing API key VERIPHONE_KEY")
        self.url_template = f"https://api.veriphone.io/v2/verify?phone={{e164}}&key={key}"
        return await super().run(ctx)
