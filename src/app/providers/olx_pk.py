"""
Provider: olx_pk

Data source: OLX Pakistan public item search results.

Terms / licensing: Unofficial scraped classifieds; OLX terms prohibit aggressive scraping.

Rate limits: 1 concurrent / 0.5 req/s; 20s Playwright timeout.

Confidence rationale: Listing titles/prices/cities/dates: confidence 50, half-life 7d.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice.
Failures are isolated to this provider.
"""

from typing import Any

from app.models import FieldResult

from ._engines import ScrapeProvider
from .base_provider import ProviderContext


class OlxPkProvider(ScrapeProvider):
    """olx_pk Playwright scraper driven by isolated YAML selectors."""

    name = "olx_pk"
    kind = "phone"
    tier = "tier2"
    weight = 50
    reliability = 0.5
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 7.0
    half_life_bucket = "presence"
    url_template = "https://www.olx.com.pk/items/q-{digits}"
    selector_file = "olx_pk.yaml"
    declared_fields = frozenset(
        {"name_candidates", "tags", "spam_score", "address_fragments", "olx_listings", "listings"}
    )

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        fields = super().parse_response(ctx, status, body, sha)
        values: dict[str, list[Any]] = {
            f.key: (f.value if isinstance(f.value, list) else [])
            for f in fields
            if f.key.startswith("listing_")
        }
        listings = [
            {
                "title": title,
                "price": values.get("listing_prices", [None])[i]
                if i < len(values.get("listing_prices", []))
                else None,
                "city": values.get("listing_cities", [None])[i]
                if i < len(values.get("listing_cities", []))
                else None,
                "date": values.get("listing_dates", [None])[i]
                if i < len(values.get("listing_dates", []))
                else None,
            }
            for i, title in enumerate(values.get("listing_titles", []))
        ]
        if listings:
            fields.extend(
                [
                    self.make_field("olx_listings", listings, 50, artifact_sha256=sha),
                    self.make_field("listings", listings, 50, artifact_sha256=sha),
                ]
            )
        return fields
