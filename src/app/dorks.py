"""Template-driven dork generation for phone and email subjects."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

TEMPLATES: dict[str, tuple[str, ...]] = {
    "phone": (
        'site:{domain} "{value}"',
        '"{value}" filetype:pdf',
        '"{value}" (cv OR resume OR "contact me")',
        '"{value}" (invoice OR "wire" OR bank)',
        'intitle:"index of" "{value}"',
        '"{name}" "{city}"',
        '"{value}" site:pastebin.com',
    ),
    "email": (
        'site:{domain} "{value}"',
        '"{value}" filetype:pdf',
        '"{value}" (cv OR resume OR "contact me")',
        '"{value}" (invoice OR "wire" OR bank)',
        'intitle:"index of" "{value}"',
        '"{name}" "{city}"',
        '"{value}" site:pastebin.com',
    ),
    "name": (
        '"{value}" filetype:pdf',
        '"{value}" (cv OR resume OR "contact me")',
    ),
}

DEDICATED_DOMAINS = frozenset(
    {
        "github.com",
        "gitlab.com",
        "truecaller.com",
        "sync.me",
        "callapp.com",
        "olx.com.pk",
        "facebook.com",
        "pastebin.com",
        "psbdmp.ws",
        "gravatar.com",
    }
)

HIT_TYPES = (
    ("listing", ("olx", "craigslist", "classified", "marketplace", "ebay", "amazon")),
    ("social", ("facebook", "instagram", "twitter", "x.com", "linkedin", "tiktok", "reddit")),
    ("business", ("invoice", "billing", "payment", "bank", "company", "contact")),
    ("directory", ("directory", "yellowpages", "justdial", "whitepages", "pagesjaunes")),
    ("forum", ("forum", "thread", "post", "blog", "comment")),
)


def normalize_query(query: str) -> str:
    """Collapse whitespace and case for cross-engine deduplication."""
    return re.sub(r"\s+", " ", query.strip().lower())


def dedupe_queries(queries: list[str]) -> list[str]:
    """Dedupe queries by normalized form while preserving order."""
    seen: set[str] = set()
    out: list[str] = []
    for q in queries:
        key = normalize_query(q)
        if key not in seen:
            seen.add(key)
            out.append(q)
    return out


def generate_dorks(
    subject_type: str,
    value: str,
    formats: dict[str, str] | None = None,
    context: dict[str, Any] | None = None,
) -> list[str]:
    """Produce deduplicated queries from templates for every format variant."""
    context = context or {}
    variants = list((formats or {}).values()) or [value]
    name = context.get("name")
    city = context.get("city")
    domain = context.get("domain") or ("pk" if subject_type == "phone" else "")
    queries: list[str] = []
    seen: set[str] = set()
    for variant in dict.fromkeys(variants + [value]):
        for template in TEMPLATES.get(subject_type, ()):
            if "{name}" in template and (not name or not city):
                continue
            q = template.format(
                value=variant,
                domain=domain,
                name=name or "",
                city=city or "",
            )
            key = normalize_query(q)
            if key not in seen:
                seen.add(key)
                queries.append(q)
    return queries


def guess_hit_type(title: str, url: str) -> str:
    """Heuristically classify a search result without fabricating entities."""
    hay = f"{title} {url}".lower()
    for label, needles in HIT_TYPES:
        if any(n in hay for n in needles):
            return label
    return "other"


def host_of(url: str) -> str:
    try:
        return urlparse(url).netloc.lower().removeprefix("www.")
    except ValueError:
        return ""


def filter_dedicated(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Skip results whose domain is already covered by a dedicated provider."""
    return [h for h in hits if host_of(str(h.get("url", ""))) not in DEDICATED_DOMAINS]


def dedupe_hits(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Dedupe results by normalized URL."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for hit in hits:
        url = re.sub(r"^https?://", "", str(hit.get("url", ""))).rstrip("/").lower()
        if url and url not in seen:
            seen.add(url)
            out.append(hit)
    return out
