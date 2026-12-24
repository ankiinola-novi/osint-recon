"""
Provider: facebook_pages

Data source: Facebook public search result page (first results only).

Terms / licensing: Unofficial scraped social site; login walls and ToS restrictions apply.

Rate limits: 1 concurrent / 0.5 req/s; 20s Playwright timeout.

Confidence rationale: Page titles: confidence 40, half-life 7d.

Fragility: Unofficial scraped HTML; selectors and anti-bot measures change without notice.
Failures are isolated to this provider.
"""

from urllib.parse import quote

from ._engines import ScrapeProvider
from .base_provider import ProviderContext


class FacebookPagesProvider(ScrapeProvider):
    """facebook_pages Playwright scraper driven by isolated YAML selectors.

    Loads only the first page of a `site:facebook.com "<variants>"` dork. Fragile:
    search markup and login walls change without notice; failures are isolated.
    """

    name = "facebook_pages"
    kind = "phone"
    tier = "tier2"
    weight = 40
    reliability = 0.4
    cost_class = "free"
    cost_units = 0.0
    network = True
    half_life_days = 7.0
    half_life_bucket = "presence"
    url_template = "https://html.duckduckgo.com/html/?q={query}"
    selector_file = "facebook_pages.yaml"
    declared_fields = frozenset(
        {"name_candidates", "tags", "spam_score", "address_fragments", "olx_listings", "listings"}
    )

    def build_url(self, ctx: ProviderContext) -> str:
        variants = list(dict.fromkeys(list((ctx.formats or {}).values()) + [ctx.normalized_input]))
        clauses = " OR ".join(f'"{v}"' for v in variants[:3])
        return self.url_template.format(query=quote(f"site:facebook.com {clauses}"))
