"""
Provider: emailrep

Data source: EmailRep.io public reputation API (api.emailrep.io/email/<email>), free tier.

Terms / licensing: Freemium API with EMAILREP_KEY header; provider terms apply.
Rate limits: 100 req/day free tier; 8s timeout.

Confidence rationale: Reputation, breach hints, and profile signals (0.65, 30d half-life).
Breach hints are not treated as confirmed breaches.
"""

from __future__ import annotations

from app.models import FieldResult

from ._engines import GenericJsonFieldProvider
from .base_provider import ProviderContext


class EmailrepProvider(GenericJsonFieldProvider):
    """EmailRep.io reputation signals."""

    name = "emailrep"
    kind = "email"
    tier = "tier3"
    weight = 65
    reliability = 0.65
    cost_class = "free_tier"
    cost_units = 0.0
    requires_key = True
    key_env = "EMAILREP_KEY"
    network = True
    half_life_days = 30.0
    half_life_bucket = "breach"
    timeout_kind = "default"
    url_template = "https://api.emailrep.io/email/{value}"
    field_map = {
        "reputation": "reputation",
        "suspicious": "suspicious",
        "references": "details.references",
        "blacklisted": "details.blacklisted",
        "malicious_activity": "details.malicious_activity",
        "credentials_leaked": "details.credentials_leaked",
        "data_breach": "details.data_breach",
        "first_seen": "details.first_seen",
        "last_seen": "details.last_seen",
    }
    emit_confidence = 65
    wrap_key = "verifier"
    declared_fields = frozenset({"verifier"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        key = self.settings.key_for_env(self.key_env)
        if not key:
            raise RuntimeError("Missing API key EMAILREP_KEY")
        self.headers = {"Key": key, "Accept": "application/json"}
        return await super().run(ctx)
