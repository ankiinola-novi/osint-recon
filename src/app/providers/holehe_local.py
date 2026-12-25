"""
Provider: holehe_local

Data source: Locally installed `holehe <email>` CLI (https://github.com/megadose/holehe),
which checks ~120 public site registration endpoints. Delegates only if the binary is on PATH.

Terms / licensing: Holehe is MIT-licensed; target sites' terms apply; low-volume use.

Rate limits: Governed by local holehe tool; 8s timeout enforced by this app.

Confidence rationale: Registration booleans from holehe (0.70, 14d half-life) merged into
account_hits with explicit source attribution; stdout is archived before parsing.
"""

from __future__ import annotations

import re

from app.models import FieldResult

from ._engines import CommandToolProvider
from .base_provider import ProviderContext


class HoleheLocalProvider(CommandToolProvider):
    """Delegate to locally installed holehe binary."""

    name = "holehe_local"
    kind = "email"
    tier = "tier3"
    weight = 70
    reliability = 0.70
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 14.0
    half_life_bucket = "presence"
    timeout_kind = "default"
    binary = "holehe"
    args_template = ["{value}"]
    declared_fields = frozenset({"holehe_hits"})

    def parse_response(
        self, ctx: ProviderContext, status: int, stdout: str | bytes, sha: str | None
    ) -> list[FieldResult]:
        text = stdout.decode("utf-8", errors="replace") if isinstance(stdout, bytes) else stdout
        hits: dict[str, bool] = {}
        for line in text.splitlines():
            clean = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
            m = re.match(r"\[(?:\+|x|-)\]\s+([A-Za-z0-9_.-]+)", clean)
            if not m:
                continue
            site = m.group(1).lower()
            if clean.startswith("[+]"):
                hits[site] = True
            elif clean.startswith("[x]") or clean.startswith("[-]"):
                hits[site] = False
        if not hits:
            return []
        return [
            self.make_field("holehe_hits", hits, 70, artifact_sha256=sha),
            self.make_field("account_hits", hits, 70, artifact_sha256=sha),
        ]
