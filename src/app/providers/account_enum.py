"""
Provider: account_enum

Data source: Data-driven per-site HTTP rules in app/providers/rules/*.yaml covering ~60
public account endpoints; optional delegation to locally installed `holehe` (separate
provider). No private/authenticated endpoints.

Terms / licensing: Public endpoints of each listed site; respective site terms apply.
These are unauthenticated existence checks at low volume (5 global / 2 per host).

Confidence rationale: Each rule declares its own confidence (typically 75-95) and
half-life (14-90d). Soft-404 detection uses a per-run random-address baseline body hash
cached 24h. Ambiguous status or baseline collision returns "unknown", never a guess.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, Field, ValidationError

from app.http_client import fetch
from app.models import FieldResult

from ._engines import RULES_DIR
from .base_provider import BaseProvider, ProviderContext


class AccountRule(BaseModel):
    site: str
    url: str
    method: str = "GET"
    exists_when: list[int] = Field(default_factory=lambda: [200])
    absent_when: list[int] = Field(default_factory=lambda: [404])
    body_contains: list[str] = Field(default_factory=list)
    body_not_contains: list[str] = Field(default_factory=list)
    soft404: str | None = None
    json_field: dict[str, Any] | None = None
    header_check: dict[str, str] | None = None
    confidence: int = Field(default=80, ge=0, le=100)
    half_life_days: float = 14.0
    requires: str = "none"
    experimental: bool = False
    headers: dict[str, str] = Field(default_factory=dict)


# Baseline body hashes cached 24h per (site, url template) for soft-404 detection.
BASELINE_TTL_SECONDS = 86400
_BASELINE_CACHE: dict[tuple[str, str], tuple[str, float]] = {}


def load_rules() -> list[AccountRule]:
    """Load and validate every YAML rule; invalid rules are skipped with a log line."""
    logger = logging.getLogger(__name__)
    rules: list[AccountRule] = []
    for path in sorted(RULES_DIR.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            rules.append(AccountRule.model_validate(raw))
        except (ValidationError, yaml.YAMLError, OSError) as exc:
            logger.warning(
                "rule_invalid",
                extra={"context": {"file": path.name, "error": exc.__class__.__name__}},
            )
    return rules


def _lookup_json(data: Any, path: str) -> Any:
    cur = data
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


class AccountEnumProvider(BaseProvider):
    """Concurrent, rule-driven account existence checker."""

    name = "account_enum"
    kind = "email"
    tier = "tier3"
    weight = 75
    reliability = 0.75
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 14.0
    half_life_bucket = "presence"
    timeout_kind = "default"
    declared_fields = frozenset({"account_hits", "account_enum_details"})

    async def _capture_baseline(self, ctx: ProviderContext, rule: AccountRule) -> str | None:
        """Fetch a random-address baseline once and cache its SHA for 24 hours."""
        if rule.soft404 != "hash_compare" or ctx.http_client is None or ctx.raw_store is None:
            return None
        cache_key = (rule.site, rule.url)
        cached = _BASELINE_CACHE.get(cache_key)
        if cached and cached[1] > time.time():
            return cached[0]
        random_local = uuid.uuid4().hex[:16]
        url = rule.url.format(
            email_local=random_local,
            email_domain=ctx.domain or "",
            email=ctx.normalized_input,
            local=random_local,
            domain=ctx.domain or "",
        )
        if (
            urlparse(url).hostname
            != urlparse(
                rule.url.format(
                    email_local="x",
                    email_domain=ctx.domain or "",
                    email=ctx.normalized_input,
                    local="x",
                    domain=ctx.domain or "",
                )
            ).hostname
        ):
            return None
        try:
            resp = await fetch(
                ctx.http_client,
                url,
                method=rule.method,
                timeout=self.settings.timeout_for(),
                headers=rule.headers,
            )
            sha, _, _ = ctx.raw_store.save(
                self.name,
                ctx.job_id or "baseline",
                body=resp.content,
                headers=dict(resp.headers),
                status=resp.status_code,
                url=url,
            )
            sidecar = ctx.raw_store.read_sidecar(sha)
            if sidecar:
                sidecar["kind"] = "soft404_baseline"
                sidecar["baseline_sha256"] = sha
                (ctx.raw_store.root / sha[:2] / f"{sha}.json").write_text(
                    json.dumps(sidecar), encoding="utf-8"
                )
            _BASELINE_CACHE[cache_key] = (sha, time.time() + BASELINE_TTL_SECONDS)
            return sha
        except Exception:
            return None

    async def _check(
        self,
        ctx: ProviderContext,
        rule: AccountRule,
        global_sem: asyncio.Semaphore,
        host_sems: dict[str, asyncio.Semaphore],
    ) -> tuple[str, Any]:
        url = rule.url.format(
            email_local=ctx.local_part or "",
            email_domain=ctx.domain or "",
            email=ctx.normalized_input,
            local=ctx.local_part or "",
            domain=ctx.domain or "",
        )
        host = urlparse(url).netloc
        host_sem = host_sems.setdefault(
            host, asyncio.Semaphore(self.settings.concurrency.account_enum_per_host)
        )
        async with global_sem, host_sem:
            if ctx.http_client is None:
                return rule.site, "unknown"
            try:
                resp = await fetch(
                    ctx.http_client,
                    url,
                    method=rule.method,
                    timeout=self.settings.timeout_for(),
                    headers=rule.headers,
                )
            except Exception:
                return rule.site, "unknown"
        body = resp.content.decode("utf-8", errors="replace")
        sha = None
        if ctx.raw_store is not None and ctx.job_id:
            sha, _, _ = ctx.raw_store.save(
                self.name,
                ctx.job_id,
                body=resp.content,
                headers=dict(resp.headers),
                status=resp.status_code,
                url=url,
                method=rule.method,
            )
        baseline = await self._capture_baseline(ctx, rule)
        verdict = self._evaluate(rule, resp.status_code, body, dict(resp.headers), sha, baseline)
        return rule.site, verdict

    def _evaluate(
        self,
        rule: AccountRule,
        status: int,
        body: str,
        headers: dict[str, str],
        sha: str | None,
        baseline: str | None,
    ) -> Any:
        if status in rule.exists_when:
            found = True
        elif status in rule.absent_when:
            found = False
        else:
            return "unknown"
        if rule.soft404 == "hash_compare":
            if baseline is None and sha is not None:
                return "unknown"
            if baseline == sha:
                found = False
        if (
            found
            and rule.body_contains
            and not all(needle in body for needle in rule.body_contains)
        ):
            found = False
        if (
            found
            and rule.body_not_contains
            and any(needle in body for needle in rule.body_not_contains)
        ):
            found = False
        if rule.json_field:
            try:
                data = json.loads(body)
                value = _lookup_json(data, str(rule.json_field.get("path", "")))
                expected = rule.json_field.get("equals")
                if expected is not None and value != expected:
                    found = False
            except (ValueError, TypeError):
                return "unknown"
        if rule.header_check:
            name = str(rule.header_check.get("name", "")).lower()
            expected = rule.header_check.get("equals")
            actual = {k.lower(): v for k, v in headers.items()}.get(name)
            if expected is not None and actual != expected:
                found = False
        return found

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        global_sem = asyncio.Semaphore(self.settings.concurrency.account_enum_global)
        host_sems: dict[str, asyncio.Semaphore] = {}
        rules = [r for r in load_rules() if not r.experimental]
        tasks = [self._check(ctx, rule, global_sem, host_sems) for rule in rules]
        results = await asyncio.gather(*tasks)
        hits: dict[str, Any] = dict(results)
        details = [
            {
                "site": site,
                "status": verdict,
                "confidence": r.confidence,
                "half_life_days": r.half_life_days,
            }
            for r, (site, verdict) in zip(rules, results, strict=True)
            if verdict is not False
        ]
        return [
            self.make_field("account_hits", hits, 75),
            self.make_field("account_enum_details", details, 70),
        ]
