"""
Provider: dork_brave

Data source: Brave Search results page.

Terms / licensing: Brave Search terms; low-volume use only.

Rate limits: 2 pages per query; 10s timeout.

Confidence rationale: Search snippets reliability 0.35, 7d half-life.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice.
Failures are isolated to this provider.
"""

from ._engines import DorkProvider


class DorkBraveProvider(DorkProvider):
    """Independent Brave dork provider."""

    name = "dork_brave"
    kind = "both"
    engine_name = "brave"
    search_url = "https://search.brave.com/search?q={q}&page={page}"
    reliability = 0.35
    weight = 35
    scrape = True
    declared_fields = frozenset({"dork_hits", "dork_hit_count"})
