"""API publique Greenhouse : https://boards-api.greenhouse.io/v1/boards/<board>/jobs"""

from __future__ import annotations

from typing import Any

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item
from crawler.http import PoliteClient
from crawler.models import Source


def parse_jobs(data: dict[str, Any]) -> list[Item]:
    items = []
    for job in data.get("jobs", []):
        location = (job.get("location") or {}).get("name", "")
        items.append(Item(title=job.get("title", ""), url=job.get("absolute_url", ""),
                          extra=location))
    return items


@api_adapter("boards-api.greenhouse.io")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    resp = await client.get(source.url)
    return parse_jobs(resp.json())
