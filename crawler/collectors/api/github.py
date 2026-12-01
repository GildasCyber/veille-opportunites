"""API de recherche GitHub : https://api.github.com/search/issues?q=label:bounty+state:open

Issues open source avec une prime (Algora, IssueHunt… posent ces labels). Sans jeton,
GitHub permet 10 recherches par minute : largement assez à une requête toutes les 6 h.
"""

from __future__ import annotations

from typing import Any

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item
from crawler.http import PoliteClient
from crawler.models import Source

REPO_PREFIX = "https://api.github.com/repos/"


def parse_issues(data: dict[str, Any]) -> list[Item]:
    items = []
    for issue in data.get("items", []):
        repo = (issue.get("repository_url") or "").removeprefix(REPO_PREFIX)
        labels = ", ".join(lb.get("name", "") for lb in issue.get("labels") or [])
        extra = " · ".join(p for p in (repo, labels) if p)
        items.append(Item(title=issue.get("title", ""), url=issue.get("html_url", ""),
                          extra=extra))
    return items


@api_adapter("api.github.com")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    resp = await client.get(source.url, headers={"Accept": "application/vnd.github+json"})
    return parse_issues(resp.json())
