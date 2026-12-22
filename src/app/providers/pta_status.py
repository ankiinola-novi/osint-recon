"""
Provider: pta_status

Data source: PTA (Pakistan Telecommunication Authority) public device/IMEI status endpoint if reachable.

Terms / licensing: Government public service; availability and legality of automated access varies.

Rate limits: 1 request per run; 8s timeout.

Confidence rationale: Blocked/active status reliability 0.75, 180d half-life; absence is reported, never guessed.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice. Failures are isolated to this provider.
"""

from ._engines import GenericJsonFieldProvider


class PtaStatusProvider(GenericJsonFieldProvider):
    """PTA blocked/active lookup (opt-in, fragile)."""

    name = "pta_status"
    kind = "phone"
    tier = "tier4"
    weight = 75
    reliability = 0.75
    cost_class = "paid"
    cost_units = 1.0
    network = True
    experimental = True
    half_life_days = 180.0
    url_template = "https://dirbs.pta.gov.pk/drs/api/v1/subscribers?msisdn={digits}"
    field_map = {"pta_status": "status", "pta_block_status": "block_status"}
    emit_confidence = 75
    wrap_key = None
    declared_fields = frozenset({"pta_status", "pta_block_status"})
