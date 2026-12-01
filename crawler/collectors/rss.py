"""Collecteur `rss` : lit un flux RSS ou Atom avec feedparser."""

from __future__ import annotations

import feedparser

from crawler.collectors.base import CollectResult, Item, register
from crawler.http import PoliteClient
from crawler.models import Source


def parse_feed(text: str) -> list[Item]:
    feed = feedparser.parse(text)
    items = []
    for entry in feed.entries:
        title = (entry.get("title") or "").strip()
        link = (entry.get("link") or "").strip()
        if not title and not link:
            continue
        items.append(Item(title=title, url=link, extra=(entry.get("published") or "").strip()))
    return items


@register("rss")
async def collect_rss(source: Source, client: PoliteClient) -> CollectResult:
    # Le téléchargement passe par notre client poli ; feedparser ne fait que l'analyse.
    resp = await client.get(source.url)
    return CollectResult(kind="items", items=parse_feed(resp.text))
