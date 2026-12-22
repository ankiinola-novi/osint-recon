"""
Provider: syncme

Data source: sync.me public reverse-phone search page.

Terms / licensing: Unofficial scraped site; no API terms.

Rate limits: 1 concurrent / 0.5 req/s; 20s Playwright timeout.

Confidence rationale: Name/address fragments: confidence 45, half-life 30d.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice. Failures are isolated to this provider.
"""

from ._engines import ScrapeProvider


class SyncmeProvider(ScrapeProvider):
    """syncme Playwright scraper driven by isolated YAML selectors."""

    name = "syncme"
    kind = "phone"
    tier = "tier2"
    weight = 45
    reliability = 0.45
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 30.0
    half_life_bucket = "presence"
    url_template = "https://sync.me/search/?number={e164}"
    selector_file = "syncme.yaml"
    declared_fields = frozenset(
        {"name_candidates", "tags", "spam_score", "address_fragments", "olx_listings", "listings"}
    )
