"""
Provider: callapp

Data source: CallApp public web search page.

Terms / licensing: Unofficial scraped site; no API terms.

Rate limits: 1 concurrent / 0.5 req/s; 20s Playwright timeout.

Confidence rationale: Caller name/spam tags: confidence 45, half-life 30d.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice.
Failures are isolated to this provider.
"""

from ._engines import ScrapeProvider


class CallappProvider(ScrapeProvider):
    """callapp Playwright scraper driven by isolated YAML selectors."""

    name = "callapp"
    kind = "phone"
    tier = "tier2"
    weight = 45
    reliability = 0.45
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 30.0
    half_life_bucket = "presence"
    url_template = "https://callapp.com/search/{digits}"
    selector_file = "callapp.yaml"
    declared_fields = frozenset(
        {"name_candidates", "tags", "spam_score", "address_fragments", "olx_listings", "listings"}
    )
