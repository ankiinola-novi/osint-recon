"""
Provider: dork_bing

Data source: Bing web search results page.

Terms / licensing: Microsoft Services Agreement; low-volume use only.

Rate limits: 2 pages per query; 10s timeout.

Confidence rationale: Search snippets reliability 0.35, 7d half-life.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice.
Failures are isolated to this provider.
"""

from ._engines import DorkProvider


class DorkBingProvider(DorkProvider):
    """Independent Bing dork provider."""

    name = "dork_bing"
    kind = "both"
    engine_name = "bing"
    search_url = "https://www.bing.com/search?q={q}&first={page}"
    reliability = 0.35
    weight = 35
    scrape = True
    declared_fields = frozenset({"dork_hits", "dork_hit_count"})
