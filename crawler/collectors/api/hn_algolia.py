"""API Algolia de Hacker News : https://hn.algolia.com/api/v1/search_by_date?query=…

On ne garde que les fils (stories) ; sans lien externe, on pointe vers la discussion HN.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item
from crawler.http import PoliteClient
from crawler.models import Source

HN_ITEM = "https://news.ycombinator.com/item?id="


def parse_hits(data: dict[str, Any]) -> list[Item]:
    items = []
    for hit in data.get("hits", []):
        title = hit.get("title") or hit.get("story_title") or ""
        if not title:
            continue
        url = hit.get("url") or f"{HN_ITEM}{hit.get('objectID', '')}"
        items.append(Item(title=title, url=url, extra=(hit.get("created_at") or "")[:10]))
    return items


def stories_only(url: str) -> str:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    query.setdefault("tags", "story")
    return urlunsplit(parts._replace(query=urlencode(query)))


@api_adapter("hn.algolia.com")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    resp = await client.get(stories_only(source.url))
    return parse_hits(resp.json())
