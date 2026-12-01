"""API publique CTFtime : https://ctftime.org/api/v1/events/ (CTF à venir)."""

from __future__ import annotations

import time
from typing import Any

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item
from crawler.http import PoliteClient
from crawler.models import Source

WINDOW_DAYS = 60


def parse_events(data: list[dict[str, Any]]) -> list[Item]:
    items = []
    for ev in data:
        where = "sur place" if ev.get("onsite") else "online"
        start = (ev.get("start") or "")[:10]
        extra = " · ".join(p for p in (start, where, ev.get("format", "")) if p)
        items.append(Item(title=ev.get("title", ""), url=ev.get("ctftime_url") or ev.get("url", ""),
                          extra=extra))
    return items


@api_adapter("ctftime.org")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    now = int(time.time())
    sep = "&" if "?" in source.url else "?"
    url = f"{source.url}{sep}limit=100&start={now}&finish={now + WINDOW_DAYS * 86400}"
    resp = await client.get(url)
    return parse_events(resp.json())
