"""
Provider: whatsapp_deep

Data source: Public https://wa.me/<digits> landing page rendered with Playwright; optional
public profile photo downloaded from the og:image URL. No private WhatsApp API.

Terms / licensing: Unofficial public web endpoint; no documented SLA or API terms; use
respectfully and at low volume. Rate limit: 1 concurrent / 0.5 req/s via config.yaml.

Confidence rationale: Registration state and og:description (about text) reliability 0.80,
half-life 7 days (presence data). Business flags and name candidates are lower confidence
(0.65) because wa.me markup changes frequently. Profile photo hash enables later diffs.

Fragility: Meta changes wa.me HTML and anti-automation checks without notice; parser is
isolated so failures return an error entry and never affect other providers.
"""

from __future__ import annotations

import hashlib
import html
import re
import time
from urllib.parse import urlparse

from app.http_client import playwright_fetch
from app.models import FieldResult

from ._engines import clean_text, read_artifact
from .base_provider import BaseProvider, ProviderContext


def _meta(content: str, key: str) -> str | None:
    patterns = (
        rf'<meta[^>]+property=["\']{re.escape(key)}["\'][^>]+content=["\']([^"\']*)["\']',
        rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]+property=["\']{re.escape(key)}["\']',
        rf'<meta[^>]+name=["\']{re.escape(key)}["\'][^>]+content=["\']([^"\']*)["\']',
    )
    for pattern in patterns:
        m = re.search(pattern, content, re.I | re.S)
        if m:
            return html.unescape(m.group(1)).strip()
    return None


class WhatsappDeepProvider(BaseProvider):
    """Deep wa.me page probe with photo hash archival."""

    name = "whatsapp_deep"
    kind = "phone"
    tier = "tier1"
    weight = 80
    reliability = 0.80
    cost_class = "free"
    cost_units = 0.0
    network = True
    uses_playwright = True
    half_life_days = 7.0
    half_life_bucket = "presence"
    timeout_kind = "playwright"
    declared_fields = frozenset(
        {
            "whatsapp_registered",
            "whatsapp",
            "whatsapp_about",
            "whatsapp_business",
            "whatsapp_business_category",
            "whatsapp_photo_hash",
            "whatsapp_name",
            "name_candidates",
        }
    )

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        if ctx.artifact_sha256:
            return await self.parse_artifact(ctx, ctx.artifact_sha256)
        digits = re.sub(r"\D", "", ctx.e164 or ctx.normalized_input)
        url = f"https://wa.me/{digits}"
        started = time.monotonic()
        content, status, headers, _ = await playwright_fetch(
            url,
            timeout=self.settings.timeout_for("playwright"),
            profile_root=self.settings.resolve_path(self.settings.raw_dir) / "playwright",
            host="wa.me",
        )
        sha = self.capture(
            ctx,
            body=content.encode("utf-8"),
            headers=headers,
            status=status,
            elapsed_s=time.monotonic() - started,
            url=url,
        )
        archived = read_artifact(ctx, sha).decode("utf-8", errors="replace")
        fields = self.parse_response(ctx, status, archived.encode("utf-8"), sha)
        photo_url = self.photo_url_from(archived)
        if photo_url and ctx.http_client is not None:
            try:
                started = time.monotonic()
                resp = await ctx.http_client.get(photo_url, timeout=self.settings.timeout_for())
                if resp.status_code == 200 and resp.content:
                    photo_sha = self.capture(
                        ctx,
                        body=resp.content,
                        headers=dict(resp.headers),
                        status=resp.status_code,
                        elapsed_s=time.monotonic() - started,
                        url=photo_url,
                    )
                    fields.append(
                        self.make_field(
                            "whatsapp_photo_hash",
                            photo_sha or hashlib.sha256(resp.content).hexdigest(),
                            75,
                            artifact_sha256=photo_sha,
                        )
                    )
            except Exception:  # noqa: BLE001 - photo failure never aborts registration result
                pass
        return fields

    @staticmethod
    def photo_url_from(content: str) -> str | None:
        """Extract the public profile image URL from the archived landing page."""
        url = _meta(content, "og:image")
        return url if url and urlparse(url).scheme in ("http", "https") else None

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        content = body.decode("utf-8", errors="replace")
        low = content.lower()
        invalid = any(
            token in low
            for token in (
                "phone number shared via url is invalid",
                "invalid phone number",
                "not on whatsapp",
            )
        )
        title = _meta(content, "og:title") or ""
        description = _meta(content, "og:description") or ""
        about = clean_text(description) if description else None
        registered = status == 200 and not invalid and bool(title)
        business = "business" in low or "business" in (description or "").lower()
        category_match = re.search(r"business category[:\s]+([^<\n]{2,60})", content, re.I)
        category = clean_text(category_match.group(1)) if category_match else None
        name_match = re.search(r"<title[^>]*>(.*?)</title>", content, re.I | re.S)
        name = clean_text(name_match.group(1)).split("|")[0].strip() if name_match else None
        if (
            not name
            and title
            and title.lower() not in {"whatsapp", "whatsapp messenger"}
            and registered
        ):
            name = clean_text(title)
        photo_url = self.photo_url_from(content)
        return [
            self.make_field("whatsapp_registered", registered, 80, artifact_sha256=sha),
            self.make_field(
                "whatsapp",
                {
                    "registered": registered,
                    "business": business,
                    "business_category": category,
                    "about": about,
                    "photo_url": photo_url,
                },
                80,
                artifact_sha256=sha,
            ),
            self.make_field("whatsapp_about", about, 70, artifact_sha256=sha),
            self.make_field("whatsapp_business", business, 65, artifact_sha256=sha),
            self.make_field("whatsapp_business_category", category, 60, artifact_sha256=sha),
            self.make_field("whatsapp_name", name, 65, artifact_sha256=sha),
            self.make_field("name_candidates", [name] if name else [], 65, artifact_sha256=sha),
        ]

    async def parse_artifact(self, ctx: ProviderContext, sha: str) -> list[FieldResult]:
        body = read_artifact(ctx, sha)
        sidecar = ctx.raw_store.read_sidecar(sha) if ctx.raw_store else None
        if not body:
            return []
        return self.parse_response(ctx, int((sidecar or {}).get("status") or 200), body, sha)
