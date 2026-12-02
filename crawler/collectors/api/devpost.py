"""Liste JSON des hackathons Devpost : https://devpost.com/api/hackathons

Ce point d'accès n'est pas documenté officiellement : il sert la page devpost.com/hackathons.
Comme pour toute source, robots.txt est respecté ; s'il l'interdit, le registre garde la
méthode `html`.
"""

from __future__ import annotations

from typing import Any

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item
from crawler.http import PoliteClient
from crawler.models import Source

DEFAULT_QUERY = "status[]=upcoming&status[]=open"


def parse_hackathons(data: dict[str, Any]) -> list[Item]:
    items = []
    for h in data.get("hackathons", []):
        place = (h.get("displayed_location") or {}).get("location", "")
        themes = ", ".join(t.get("name", "") for t in h.get("themes") or [])
        extra = " · ".join(p for p in (h.get("submission_period_dates", ""), place, themes)
                           if p)
        items.append(Item(title=h.get("title", ""), url=h.get("url", ""), extra=extra))
    return items


@api_adapter("devpost.com")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    url = source.url if "?" in source.url else f"{source.url}?{DEFAULT_QUERY}"
    resp = await client.get(url)
    return parse_hackathons(resp.json())
