"""Collecteur `html` : télécharge la page ; detect.py en extrait la zone utile."""

from __future__ import annotations

from crawler.collectors.base import CollectResult, register
from crawler.http import PoliteClient
from crawler.models import Source


@register("html")
async def collect_html(source: Source, client: PoliteClient) -> CollectResult:
    resp = await client.get(source.url)
    return CollectResult(kind="page", raw=resp.text)
