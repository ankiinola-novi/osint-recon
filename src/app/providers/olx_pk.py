"""
Provider: olx_pk

Data source: OLX Pakistan public item search results.

Terms / licensing: Unofficial scraped classifieds; OLX terms prohibit aggressive scraping.

Rate limits: 1 concurrent / 0.5 req/s; 20s Playwright timeout.

Confidence rationale: Listing titles/prices/cities/dates: confidence 50, half-life 7d.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice. Failures are isolated to this provider.
"""

from ._engines import ScrapeProvider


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
