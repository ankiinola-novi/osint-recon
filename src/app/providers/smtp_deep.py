"""
Provider: smtp_deep

Data source: Direct SMTP conversation with the highest-priority MX on port 25 (fallback
587 STARTTLS-capable host) using null sender MAIL FROM:<> and RCPT TO probes.

Terms / licensing: Standard SMTP protocol (RFC 5321); no third-party terms. Rate limit:
1 concurrent SMTP probe via config.yaml.

Confidence rationale: Full numeric code sequence is factual (0.70, 14d half-life);
catch-all detection uses a random address at the same domain and returns `inconclusive`,
never `deliverable`. Greylist codes (450/451/421) trigger one 90s retry (configurable).
"""

from __future__ import annotations

from ._engines import SmtpEngine


class SmtpDeepProvider(SmtpEngine):
    """Deep SMTP code-sequence and catch-all probe."""

    name = "smtp_deep"
    kind = "email"
    tier = "tier1"
    weight = 70
    reliability = 0.70
    cost_class = "free"
    cost_units = 0.0
    half_life_days = 14.0
    half_life_bucket = "presence"
    timeout_kind = "smtp_step"
    declared_fields = frozenset({"smtp", "smtp_status", "catch_all"})
