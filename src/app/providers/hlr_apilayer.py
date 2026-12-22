"""
Provider: hlr_apilayer

Data source: HLR API Layer current-network lookup API (hlrapi.apilayer.com).

Terms / licensing: Commercial HLR API; API key + paid quota required; provider Terms apply.

Rate limits: 1 req/s; 8s timeout.

Confidence rationale: Current HLR network and ported flag reliability 0.90, 30d half-life.
Offline carrier vs HLR carrier mismatch sets ported_likely=true.
"""

from __future__ import annotations

from app.models import FieldResult

from ._engines import HttpJsonProvider, safe_json
from .base_provider import ProviderContext


class HlrApilayerProvider(HttpJsonProvider):
    """Current HLR network, technology, ported flag, roaming."""

    name = "hlr_apilayer"
    kind = "phone"
    tier = "tier1"
    weight = 90
    reliability = 0.90
    cost_class = "paid"
    cost_units = 1.0
    requires_key = True
    key_env = "HLR_KEY"
    network = True
    half_life_days = 30.0
    half_life_bucket = "presence"
    timeout_kind = "default"
    url_template = "https://hlrapi.apilayer.com/v1/number_lookup?number={e164}"
    declared_fields = frozenset({"hlr", "carrier", "technology", "ported_likely"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        key = self.settings.key_for_env(self.key_env)
        if not key:
            raise RuntimeError("Missing API key HLR_KEY")
        self.headers = {"apikey": key}
        return await super().run(ctx)

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        data = safe_json(body)
        if status >= 400 or not isinstance(data, dict) or not data:
            return []
        hlr = {
            "carrier": data.get("carrier") or data.get("current_carrier"),
            "technology": data.get("technology"),
            "ported": data.get("ported"),
            "roaming": data.get("roaming"),
            "status": data.get("status"),
        }
        fields = [self.make_field("hlr", hlr, 90, artifact_sha256=sha)]
        if hlr["carrier"]:
            fields.append(self.make_field("carrier", hlr["carrier"], 90, artifact_sha256=sha))
            offline = self.settings.reliability.get("phone_static", 0.9)
            ported = bool(data.get("ported"))
            if not ported:
                from phonenumbers import carrier as pb_carrier

                offline_name = (
                    pb_carrier.name_for_number(ctx.parsed_phone, "en") if ctx.parsed_phone else ""
                )
                ported = bool(offline_name and offline_name.lower() != str(hlr["carrier"]).lower())
            fields.append(
                self.make_field("ported_likely", ported, 75, reliability=0.75, artifact_sha256=sha)
            )
        if hlr["technology"]:
            fields.append(self.make_field("technology", hlr["technology"], 85, artifact_sha256=sha))
        _ = offline
        return fields
