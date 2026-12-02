"""API publique RemoteOK : https://remoteok.com/api

Le premier élément de la liste est une mention légale, pas une offre. Les conditions de
RemoteOK demandent un lien vers l'offre d'origine : c'est l'URL que l'alerte affiche.
"""

from __future__ import annotations

from typing import Any

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item
from crawler.http import PoliteClient
from crawler.models import Source


def parse_jobs(data: list[dict[str, Any]]) -> list[Item]:
    items = []
    for job in data:
        if not job.get("position"):
            continue  # mention légale en tête de liste
        tags = ", ".join(job.get("tags") or [])
        extra = " · ".join(p for p in (job.get("company", ""), job.get("location", "")
                                       or "Remote", tags) if p)
        items.append(Item(title=job["position"], url=job.get("url", ""), extra=extra))
    return items


@api_adapter("remoteok.com")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    resp = await client.get(source.url)
    return parse_jobs(resp.json())
