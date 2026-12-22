"""
Provider: libphonenumber_local

Data source: Bundled python-libphonenumber (>=9.0.40) offline metadata — geocoder,
carrier map, timezones, and number types. No network call is made.

Terms / licensing: Apache-2.0 (python-libphonenumber and Google libphonenumber
metadata). Free for local, in-process use.

Rate limits: Unlimited (offline, deterministic, in-process).

Confidence rationale:
    - valid / possible / country_code: 95 (library validation against bundled metadata)
    - carrier: 85 (offline carrier map; static and may lag operator changes)
    - line_type: 85 (phonenumbers.number_type)
    - timezones: 80 (timezone map; approximate for mobile numbers)
    - region / area: 70 (geocoder description is coarse, country-level for many ranges)
    - region_code: 95 (ISO alpha-2 region derived from parsed number)

Absence of metadata is reported by omitting the field, never by fabricating a value.
"""

from __future__ import annotations

import phonenumbers
from phonenumbers import carrier, geocoder, timezone

from app.models import FieldResult

from .base_provider import BaseProvider, ProviderContext

_LINE_TYPE_LABELS: dict[int, str] = {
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


class LibphonenumberLocalProvider(BaseProvider):
    """Offline phone metadata provider; always runs before any network source."""

    name = "libphonenumber_local"
    kind = "phone"
    tier = "static"
    requires_key = False
    weight = 85
    reliability = 0.85
    cost_units = 0.0
    half_life_days = 180.0
    cost_class = "free"
    network = False
    declared_fields = frozenset(
        {
            "valid",
            "possible",
            "country_code",
            "region",
            "region_code",
            "carrier",
            "line_type",
            "area",
            "timezones",
        }
    )

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        """Derive offline metadata from ``ctx.parsed_phone`` (or parse ``ctx.e164``)."""
        parsed = ctx.parsed_phone
        if parsed is None:
            if not ctx.e164:
                return []
            try:
                parsed = phonenumbers.parse(ctx.e164, None)
            except phonenumbers.NumberParseException:
                return []

        fields: list[FieldResult] = [
            self.make_field("valid", phonenumbers.is_valid_number(parsed), 95),
            self.make_field("possible", phonenumbers.is_possible_number(parsed), 95),
            self.make_field("country_code", str(parsed.country_code), 95),
        ]

        region_code = phonenumbers.region_code_for_number(parsed)
        if region_code:
            fields.append(self.make_field("region_code", region_code, 95))

        description = geocoder.description_for_number(parsed, "en")
        if description:
            fields.append(self.make_field("region", description, 70))
            fields.append(self.make_field("area", description, 70))

        carrier_name = carrier.name_for_number(parsed, "en")
        if carrier_name:
            fields.append(self.make_field("carrier", carrier_name, 85))

        line_type = _LINE_TYPE_LABELS.get(phonenumbers.number_type(parsed))
        if line_type:
            fields.append(self.make_field("line_type", line_type, 85))

        zones = list(timezone.time_zones_for_number(parsed))
        if zones:
            fields.append(self.make_field("timezones", zones, 80))

        return fields
