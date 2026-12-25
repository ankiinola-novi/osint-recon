"""
Provider: signal_probe

Data source: Local `signal-cli -a <acct> getUserStatus <e164>` command (Signal public
registration status check via a locally configured Signal account).

Terms / licensing: signal-cli is GPL-3.0; Signal's unofficial CLI talks to Signal's service
subject to Signal's Terms of Service. Requires OSINT_SIGNAL_ACCOUNT to be configured.

Rate limits: 1 concurrent probe; 8s timeout.

Confidence rationale: Registered boolean is authoritative when returned by Signal's server
(0.85, 7d half-life); misconfiguration returns an isolated error, never a guess.
"""

from __future__ import annotations

from app.models import FieldResult

from ._engines import CommandToolProvider
from .base_provider import ProviderContext


class SignalProbeProvider(CommandToolProvider):
    """Signal registration status via local signal-cli."""

    name = "signal_probe"
    kind = "phone"
    tier = "tier1"
    weight = 85
    reliability = 0.85
    cost_class = "free"
    cost_units = 0.0
    network = True
    requires_key = True
    key_env = "SIGNAL_ACCOUNT"
    half_life_days = 7.0
    half_life_bucket = "presence"
    timeout_kind = "default"
    binary = "signal-cli"
    args_template = ["-a", "{acct}", "getUserStatus", "{e164}"]
    declared_fields = frozenset({"signal"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        acct = self.settings.key_for_env(self.key_env)
        if not acct:
            raise RuntimeError("Missing OSINT_SIGNAL_ACCOUNT")
        self.args_template = ["-a", acct, "getUserStatus", "{e164}"]
        return await super().run(ctx)

    def parse_response(
        self, ctx: ProviderContext, status: int, stdout: str | bytes, sha: str | None
    ) -> list[FieldResult]:
        text = stdout.decode("utf-8", errors="replace") if isinstance(stdout, bytes) else stdout
        low = text.lower()
        registered = True if "is registered" in low else False if "not registered" in low else None
        return [
            self.make_field(
                "signal",
                {"registered": registered},
                85 if registered is not None else 0,
                artifact_sha256=sha,
            )
        ]
