"""API publique Lever : https://api.lever.co/v0/postings/<entreprise>?mode=json"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item
from crawler.http import PoliteClient
from crawler.models import Source


def parse_postings(data: list[dict[str, Any]]) -> list[Item]:
    items = []
    for post in data:
        cats = post.get("categories") or {}
        extra = " · ".join(v for v in (cats.get("location"), cats.get("commitment")) if v)
        items.append(Item(title=post.get("text", ""), url=post.get("hostedUrl", ""),
                          extra=extra))
    return items


def with_json_mode(url: str) -> str:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    query.setdefault("mode", "json")
    return urlunsplit(parts._replace(query=urlencode(query)))


@api_adapter("api.lever.co")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    resp = await client.get(with_json_mode(source.url))
    return parse_postings(resp.json())
