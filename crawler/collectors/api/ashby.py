"""API publique Ashby : https://api.ashbyhq.com/posting-api/job-board/<board> (OpenAI…)."""

from __future__ import annotations

from typing import Any

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item
from crawler.http import PoliteClient
from crawler.models import Source


def parse_jobs(data: dict[str, Any]) -> list[Item]:
    items = []
    for job in data.get("jobs", []):
        if job.get("isListed") is False:
            continue
        remote = "Remote" if job.get("isRemote") else ""
        extra = " · ".join(p for p in (job.get("location", ""), remote,
                                       job.get("employmentType", "")) if p)
        items.append(Item(title=job.get("title", ""), url=job.get("jobUrl", ""), extra=extra))
    return items


@api_adapter("api.ashbyhq.com")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    resp = await client.get(source.url)
    return parse_jobs(resp.json())
