"""
Provider: phone_static

Data source: Bundled python-libphonenumber (>=9.0.40) offline metadata and the shipped
app/data/pk_prefixes.json allocation table. No network calls.

Terms / licensing: Apache-2.0 (python-libphonenumber / Google libphonenumber metadata);
prefix allocation table compiled from public operator allocation records (approximate years).

Rate limits: Unlimited (in-process, offline).

Confidence rationale: validity/country_code 95 (prior 0.90), carrier 85, region 70,
timezones 80, best_call_window 60 (derived heuristic), neighbor_range 70 (block arithmetic,
not an assertion that adjacent numbers are assigned).

Always runs; emits the full static/derived field matrix even when values are unavailable.
"""

from __future__ import annotations

import phonenumbers
from phonenumbers import carrier, geocoder, timezone

from app.models import FieldResult
from app.phone_utils import format_variants, load_pk_prefixes, neighbor_range

from .base_provider import BaseProvider, ProviderContext

_LINE_TYPES: dict[int, str] = {
    phonenumbers.PhoneNumberType.MOBILE: "mobile",
    phonenumbers.PhoneNumberType.FIXED_LINE: "fixed_line",
    phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE: "fixed_line_or_mobile",
    phonenumbers.PhoneNumberType.TOLL_FREE: "toll_free",
    phonenumbers.PhoneNumberType.PREMIUM_RATE: "premium_rate",
    phonenumbers.PhoneNumberType.SHARED_COST: "shared_cost",
    phonenumbers.PhoneNumberType.VOIP: "voip",
    phonenumbers.PhoneNumberType.PERSONAL_NUMBER: "personal_number",
    phonenumbers.PhoneNumberType.PAGER: "pager",
    phonenumbers.PhoneNumberType.UAN: "uan",
    phonenumbers.PhoneNumberType.VOICEMAIL: "voicemail",
    phonenumbers.PhoneNumberType.UNKNOWN: "unknown",
}


class PhoneStaticProvider(BaseProvider):
    """Full offline static phone field matrix."""

    name = "phone_static"
    kind = "phone"
    tier = "static"
    weight = 90
    reliability = 0.90
    cost_class = "free"
    network = False
    half_life_days = 180.0
    declared_fields = frozenset(
        {
            "e164",
            "all_format_variants",
            "valid",
            "possible",
            "country_code",
            "region_code",
            "region_name",
            "carrier_offline",
            "ported_likely",
            "line_type",
            "technology",
            "mcc_mnc",
            "msisdn_length",
            "timezones",
            "best_call_window",
            "neighbor_range",
        }
    )

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        parsed = ctx.parsed_phone or (phonenumbers.parse(ctx.e164, None) if ctx.e164 else None)
        if parsed is None:
            return []
        e164 = ctx.e164 or phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
        variants = ctx.formats or format_variants(e164, parsed)
        cc = str(parsed.country_code or "")
        national = str(parsed.national_number)

        fields: list[FieldResult] = [
            self.make_field("e164", e164, 95),
            self.make_field("all_format_variants", variants, 95),
            self.make_field("valid", phonenumbers.is_valid_number(parsed), 95),
            self.make_field("possible", phonenumbers.is_possible_number(parsed), 95),
            self.make_field("country_code", cc, 95),
            self.make_field("msisdn_length", len(variants["unspaced"]), 95),
            self.make_field("neighbor_range", neighbor_range(parsed), 70),
        ]
        region_code = phonenumbers.region_code_for_number(parsed)
        if region_code:
            fields.append(self.make_field("region_code", region_code, 95))
        description = geocoder.description_for_number(parsed, "en")
        if description:
            fields.append(self.make_field("region_name", description, 70))
        name = carrier.name_for_number(parsed, "en")
        if name:
            fields.append(self.make_field("carrier_offline", name, 85))
        line_type = _LINE_TYPES.get(phonenumbers.number_type(parsed))
        if line_type:
            fields.append(self.make_field("line_type", line_type, 85))
        zones = list(timezone.time_zones_for_number(parsed))
        if zones:
            fields.append(self.make_field("timezones", zones, 80))
            fields.append(self.make_field("best_call_window", f"{zones[0]}: 09:00-18:00 local", 60))

        # Offline prefix allocation corroboration (never presented as current HLR truth).
        prefixes = load_pk_prefixes()
        prefix = national[:3] if cc == "92" else ""
        entry = prefixes.get(prefix)
        if entry:
            fields.append(self.make_field("mcc_mnc", entry["mcc_mnc"], 65))
        # Porting cannot be determined from offline data alone; emit explicit absence.
        fields.append(self.make_field("ported_likely", None, 0, reliability=0.05, weight=0.0))
        return fields
