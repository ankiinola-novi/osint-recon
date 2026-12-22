"""
Provider: hunter_verifier

Data source: Hunter.io Email Verifier API (api.hunter.io/v2/email-verifier).

Terms / licensing: Commercial freemium API; HUNTER_KEY required; Hunter terms apply.
Rate limits: Quota-limited; 8s timeout.

Confidence rationale: Verification status and confidence returned by Hunter (0.70, 14d
half-life). Reported as a verdict, never as an identity assertion.
"""

from __future__ import annotations

from app.models import FieldResult

from ._engines import GenericJsonFieldProvider
from .base_provider import ProviderContext


class HunterVerifierProvider(GenericJsonFieldProvider):
    """Hunter.io email verification."""

    name = "hunter_verifier"
    kind = "email"
    tier = "tier3"
    weight = 70
    reliability = 0.70
    cost_class = "free_tier"
    cost_units = 0.0
    requires_key = True
    key_env = "HUNTER_KEY"
    network = True
    half_life_days = 14.0
    half_life_bucket = "presence"
    timeout_kind = "default"
    url_template = "https://api.hunter.io/v2/email-verifier"
    field_map = {}
    emit_confidence = 70
    wrap_key = "verifier"
    declared_fields = frozenset({"verifier"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        key = self.settings.key_for_env(self.key_env)
        if not key:
            raise RuntimeError("Missing API key HUNTER_KEY")
        self.url_template = f"https://api.hunter.io/v2/email-verifier?email={{value}}&api_key={key}"
        self.field_map = {
            "status": "data.status",
            "score": "data.score",
            "domain": "data.domain",
            "disposable": "data.disposable",
            "webmail": "data.webmail",
        }
        return await super().run(ctx)
