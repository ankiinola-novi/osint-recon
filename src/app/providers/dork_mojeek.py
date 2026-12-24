"""
Provider: dork_mojeek

Data source: Mojeek search results page.

Terms / licensing: Mojeek terms; low-volume use only.

Rate limits: 2 pages per query; 10s timeout.

Confidence rationale: Search snippets reliability 0.35, 7d half-life.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice.
Failures are isolated to this provider.
"""

from ._engines import DorkProvider


class DorkMojeekProvider(DorkProvider):
    """Independent Mojeek dork provider."""

    name = "dork_mojeek"
    kind = "both"
    engine_name = "mojeek"
    search_url = "https://www.mojeek.com/search?q={q}&p={page}"
    reliability = 0.35
    weight = 35
    scrape = True
    declared_fields = frozenset({"dork_hits", "dork_hit_count"})
