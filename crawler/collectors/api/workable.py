"""API publique Workable : https://apply.workable.com/api/v1/widget/accounts/<compte>"""

from __future__ import annotations

from typing import Any

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item
from crawler.http import PoliteClient
from crawler.models import Source


def parse_jobs(data: dict[str, Any]) -> list[Item]:
    items = []
    for job in data.get("jobs", []):
        place = ", ".join(p for p in (job.get("city", ""), job.get("country", "")) if p)
        remote = "Remote" if job.get("telecommuting") else ""
        extra = " · ".join(p for p in (place, remote, job.get("employment_type", "")) if p)
        items.append(Item(title=job.get("title", ""),
                          url=job.get("url") or job.get("shortlink", ""), extra=extra))
    return items


@api_adapter("apply.workable.com")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    resp = await client.get(source.url)
    return parse_jobs(resp.json())
