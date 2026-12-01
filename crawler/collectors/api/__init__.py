"""Collecteur `api` : choisit l'adaptateur selon le site de l'URL.

Chaque adaptateur (greenhouse.py, lever.py…) s'enregistre avec `@api_adapter(hôte)`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from crawler.collectors.base import CollectResult, Item, UnsupportedSource, register
from crawler.http import PoliteClient
from crawler.models import Source

Adapter = Callable[[Source, PoliteClient], Awaitable[list[Item]]]
ADAPTERS: dict[str, Adapter] = {}


def api_adapter(host: str) -> Callable[[Adapter], Adapter]:
    def deco(func: Adapter) -> Adapter:
        ADAPTERS[host] = func
        return func

    return deco


@register("api")
async def collect_api(source: Source, client: PoliteClient) -> CollectResult:
    host = urlsplit(source.url).netloc.lower()
    adapter = ADAPTERS.get(host)
    if adapter is None:
        raise UnsupportedSource(f"pas encore d'adaptateur API pour {host}")
    return CollectResult(kind="items", items=await adapter(source, client))


# Import des adaptateurs pour qu'ils s'enregistrent (un par ligne).
from crawler.collectors.api import ctftime, greenhouse, lever  # noqa: E402, F401
