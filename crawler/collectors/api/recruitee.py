"""API publique Recruitee : https://<entreprise>.recruitee.com/api/offers/"""

from __future__ import annotations

from typing import Any

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item
from crawler.http import PoliteClient
from crawler.models import Source


def parse_offers(data: dict[str, Any]) -> list[Item]:
    items = []
    for offer in data.get("offers", []):
        remote = "Remote" if offer.get("remote") else ""
        extra = " · ".join(p for p in (offer.get("location", ""), remote,
                                       offer.get("employment_type_code", "")) if p)
        items.append(Item(title=offer.get("title", ""), url=offer.get("careers_url", ""),
                          extra=extra))
    return items


@api_adapter("*.recruitee.com")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    resp = await client.get(source.url)
    return parse_offers(resp.json())
