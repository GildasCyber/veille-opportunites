"""API ReliefWeb v2 (OCHA) : https://api.reliefweb.int/v2/jobs et /v2/training

Depuis novembre 2025, chaque appel doit porter un `appname` approuvé par ReliefWeb
(demande gratuite). Il est lu depuis la variable RELIEFWEB_APPNAME (secret GitHub) :
sans elle, la source est ignorée avec un message clair.
"""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlencode

from crawler.collectors.api import api_adapter
from crawler.collectors.base import Item, UnsupportedSource
from crawler.http import PoliteClient
from crawler.models import Source

APPNAME_ENV = "RELIEFWEB_APPNAME"
FIELDS = ["title", "url", "date.closing", "source.shortname", "country.name", "city.name"]


def build_url(base: str, appname: str, limit: int = 50) -> str:
    params: list[tuple[str, str]] = [("appname", appname), ("preset", "latest"),
                                     ("limit", str(limit))]
    params += [("fields[include][]", f) for f in FIELDS]
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}{urlencode(params)}"


def _names(values: Any) -> str:
    return ", ".join(v.get("name") or v.get("shortname", "") for v in values or [] if v)


def parse_data(data: dict[str, Any]) -> list[Item]:
    items = []
    for entry in data.get("data", []):
        f = entry.get("fields") or {}
        closing = ((f.get("date") or {}).get("closing") or "")[:10]
        extra = " · ".join(p for p in (
            _names(f.get("source")), _names(f.get("country")), _names(f.get("city")),
            f"deadline {closing}" if closing else "") if p)
        items.append(Item(title=f.get("title", ""), url=f.get("url", ""), extra=extra))
    return items


@api_adapter("api.reliefweb.int")
async def fetch(source: Source, client: PoliteClient) -> list[Item]:
    appname = os.environ.get(APPNAME_ENV, "").strip()
    if not appname:
        raise UnsupportedSource(f"{APPNAME_ENV} absent : demande un appname à ReliefWeb")
    resp = await client.get(build_url(source.url, appname))
    return parse_data(resp.json())
