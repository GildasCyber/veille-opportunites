"""API publique Remotive : https://remotive.com/api/remote-jobs

Remotive demande de ne pas l'appeler plus de 4 fois par jour : fréquence de 360 min
dans le registre.
"""

from __future__ import annotations

from typing import Any

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item
from crawler.http import PoliteClient
from crawler.models import Source


def parse_jobs(data: dict[str, Any]) -> list[Item]:
    items = []
    for job in data.get("jobs", []):
        where = job.get("candidate_required_location", "")
        extra = " · ".join(p for p in (job.get("company_name", ""), f"Remote ({where})"
                                       if where else "Remote", job.get("job_type", "")) if p)
        items.append(Item(title=job.get("title", ""), url=job.get("url", ""), extra=extra))
    return items


@api_adapter("remotive.com")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    resp = await client.get(source.url)
    return parse_jobs(resp.json())
