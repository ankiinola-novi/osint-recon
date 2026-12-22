"""
Provider: abstract_validation

Data source: Abstract API Email Validation endpoint (api.abstractapi.com/v1/email-validation/).

Terms / licensing: Commercial freemium API; ABSTRACT_KEY required; provider terms apply.
Rate limits: Quota-limited; 8s timeout.

Confidence rationale: Server-side validation verdict (0.65, 14d half-life); reported with
provider attribution and never treated as proof of a person.
"""

from __future__ import annotations

from app.models import FieldResult

from ._engines import GenericJsonFieldProvider
from .base_provider import ProviderContext


class AbstractValidationProvider(GenericJsonFieldProvider):
    """Abstract API email validation."""

    name = "abstract_validation"
    kind = "email"
    tier = "tier3"
    weight = 65
    reliability = 0.65
    cost_class = "free_tier"
    cost_units = 0.0
    requires_key = True
    key_env = "ABSTRACT_KEY"
    network = True
    half_life_days = 14.0
    half_life_bucket = "presence"
    timeout_kind = "default"
    url_template = "https://api.abstractapi.com/v1/email-validation/"
    field_map = {}
    emit_confidence = 65
    wrap_key = "verifier"
    declared_fields = frozenset({"verifier"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        key = self.settings.key_for_env(self.key_env)
        if not key:
            raise RuntimeError("Missing API key ABSTRACT_KEY")
        self.url_template = (
            f"https://api.abstractapi.com/v1/email-validation/?api_key={key}&email={{value}}"
        )
        self.field_map = {
            "deliverability": "deliverability",
            "quality_score": "quality_score",
            "is_valid_format": "is_valid_format.value",
            "is_mx_found": "is_mx_found.value",
            "is_smtp_valid": "is_smtp_valid.value",
        }
        return await super().run(ctx)
