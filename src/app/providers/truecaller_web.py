"""
Provider: truecaller_web

Data source: https://www.truecaller.com/search/pk/<digits> public search page.

Terms / licensing: Truecaller public web pages; no API terms; scrape conservatively.

Rate limits: 1 concurrent / 0.5 req/s; 20s Playwright timeout.

Confidence rationale: Name candidates, tags, spam score, address fragments: confidence 55, half-life 30d.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice. Failures are isolated to this provider.
"""

from ._engines import ScrapeProvider


class TruecallerWebProvider(ScrapeProvider):
    """truecaller_web Playwright scraper driven by isolated YAML selectors."""

    name = "truecaller_web"
    kind = "phone"
    tier = "tier2"
    weight = 55
    reliability = 0.55
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 30.0
    half_life_bucket = "presence"
    url_template = "https://www.truecaller.com/search/pk/{digits}"
    selector_file = "truecaller_web.yaml"
    declared_fields = frozenset(
        {"name_candidates", "tags", "spam_score", "address_fragments", "olx_listings", "listings"}
    )
