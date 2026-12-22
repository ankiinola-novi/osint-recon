"""
Provider: github_commits

Data source: GitHub public commit search API (/search/commits?q=author-email:<email>).
Optional GITHUB_TOKEN raises rate limits from 10 to 30 req/min (authenticated).

Terms / licensing: GitHub REST API Terms of Service; respect rate limits and no scraping
of private data. Rate limit: 1 req/s, 8s timeout.

Confidence rationale: Commit author names tied to the exact address are among the strongest
free real-name signals (0.85, 180d half-life). Co-author trailers are weaker (0.60) and
kept separate from primary author names.
"""

from __future__ import annotations

import re
from typing import Any

from app.models import FieldResult

from ._engines import HttpJsonProvider, safe_json
from .base_provider import ProviderContext

COAUTHOR_RE = re.compile(r"Co-authored-by:\s*([^<\n]+?)\s*<([^>\n]+)>", re.I)


class GithubCommitsProvider(HttpJsonProvider):
    """Commit author/repo/date discovery by exact author email."""

    name = "github_commits"
    kind = "email"
    tier = "tier2"
    weight = 85
    reliability = 0.85
    cost_class = "free_tier"
    cost_units = 0.0
    network = True
    half_life_days = 180.0
    timeout_kind = "default"
    url_template = "https://api.github.com/search/commits?q=author-email:{value}&per_page=20"
    headers = {"Accept": "application/vnd.github+json"}
    declared_fields = frozenset({"github_commits", "github_repos", "name_candidates"})

    async def run(self, ctx: ProviderContext) -> list[FieldResult]:
        token = self.settings.key_for_env("GITHUB_TOKEN")
        if token:
            self.headers = {**self.headers, "Authorization": f"Bearer {token}"}
        return await super().run(ctx)

    def parse_response(
        self, ctx: ProviderContext, status: int, body: bytes, sha: str | None
    ) -> list[FieldResult]:
        data = safe_json(body)
        items = data.get("items", []) if isinstance(data, dict) else []
        if not isinstance(items, list):
            return []
        commits: list[dict[str, Any]] = []
        names: list[str] = []
        repos: set[str] = set()
        coauthors: list[str] = []
        for item in items[:20]:
            if not isinstance(item, dict):
                continue
            commit = item.get("commit") or {}
            author = commit.get("author") or {}
            name = str(author.get("name") or "").strip()
            repo = str((item.get("repository") or {}).get("full_name") or "")
            message = str(commit.get("message") or "")
            if repo:
                repos.add(repo)
            if name and name not in names:
                names.append(name)
            coauthors.extend(m.group(1).strip() for m in COAUTHOR_RE.finditer(message))
            commits.append(
                {
                    "name": name,
                    "date": author.get("date"),
                    "repo": repo,
                    "sha": item.get("sha"),
                    "url": item.get("html_url"),
                }
            )
        return [
            self.make_field("github_commits", commits, 80, artifact_sha256=sha),
            self.make_field("github_repos", sorted(repos), 75, artifact_sha256=sha),
            self.make_field("name_candidates", names, 80, artifact_sha256=sha),
            self.make_field("coauthor_names", sorted(set(coauthors)), 60, artifact_sha256=sha),
        ]
