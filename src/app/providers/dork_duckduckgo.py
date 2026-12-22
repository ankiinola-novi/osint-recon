"""
Provider: dork_duckduckgo

Data source: DuckDuckGo HTML results page.

Terms / licensing: DuckDuckGo terms; low-volume use only.

Rate limits: 2 pages per query; 10s timeout.

Confidence rationale: Search snippets reliability 0.35, 7d half-life.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice. Failures are isolated to this provider.
"""

from ._engines import DorkProvider


class DorkDuckduckgoProvider(DorkProvider):
    """Independent DuckDuckGo dork provider."""

    name = "dork_duckduckgo"
    kind = "both"
    engine_name = "duckduckgo"
    search_url = "https://html.duckduckgo.com/html/?q={q}&s={page}"
    reliability = 0.35
    weight = 35
    scrape = True
    declared_fields = frozenset({"dork_hits", "dork_hit_count"})
