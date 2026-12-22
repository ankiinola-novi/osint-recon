"""
Provider: pk_prefix_table

Data source: Shipped app/data/pk_prefixes.json (Pakistani mobile prefix allocations,
operator name, approximate allocation year, MCC/MNC), cross-checked against the bundled
python-libphonenumber offline carrier map.

Terms / licensing: Public allocation records; Apache-2.0 library metadata. Free for local use.

Rate limits: Unlimited (offline, deterministic).

Confidence rationale: Historical corroboration only (confidence 55, reliability 0.55);
never overrides libphonenumber or HLR data. Allocation years are approximate.
"""

from __future__ import annotations

from phonenumbers import carrier

from app.models import FieldResult
from app.phone_utils import load_pk_prefixes

from .base_provider import BaseProvider, ProviderContext


class PkPrefixTableProvider(BaseProvider):
    """Offline Pakistani prefix history corroboration."""

    name = "pk_prefix_table"
    kind = "phone"
    tier = "static"
    weight = 55
    reliability = 0.55
    cost_class = "free"
    network = False
    half_life_days = 180.0
    declared_fields = frozenset({"carrier_prefix_history", "carrier_corroboration"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        parsed = ctx.parsed_phone
        if parsed is None or parsed.country_code != 92:
            return []
        national = str(parsed.national_number)
        entry = load_pk_prefixes().get(national[:3])
        if entry is None:
            return []
        offline = carrier.name_for_number(parsed, "en")
        corroborated = bool(offline and offline.lower() == str(entry["operator"]).lower())
        history = [
            {
                "operator": entry["operator"],
                "allocation_year": entry["allocation_year"],
                "mcc_mnc": entry["mcc_mnc"],
                "cross_checked_with_libphonenumber": corroborated,
            }
        ]
        return [
            self.make_field("carrier_prefix_history", history, 55),
            self.make_field(
                "carrier_corroboration",
                {"operator": entry["operator"], "agrees_with_offline": corroborated},
                55,
            ),
        ]
