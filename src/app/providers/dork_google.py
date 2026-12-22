"""
Provider: dork_google

Data source: Google web search results page.

Terms / licensing: Google Terms of Service prohibit automated scraping; low-volume, single-user use only.

Rate limits: 2 pages per query; 10s timeout.

Confidence rationale: Search snippets reliability 0.35, 7d half-life.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice. Failures are isolated to this provider.
"""

from ._engines import DorkProvider


class DorkGoogleProvider(DorkProvider):
    """Independent Google dork provider."""

    name = "dork_google"
    kind = "both"
    engine_name = "google"
    search_url = "https://www.google.com/search?q={q}&page={page}"
    reliability = 0.35
    weight = 35
    scrape = True
    declared_fields = frozenset({"dork_hits", "dork_hit_count"})
