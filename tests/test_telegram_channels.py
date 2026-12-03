"""Collecteur `telegram` : page publique t.me/s/<canal>, sans compte ni secret."""

import httpx
import pytest

from crawler.collectors import get_collector
from crawler.collectors.base import UnsupportedSource
from crawler.collectors.telegram import parse_channel, preview_url
from tests.conftest import fixture_text, make_client, make_source


def test_preview_url_accepts_both_forms():
    assert preview_url("https://t.me/haminhappy") == "https://t.me/s/haminhappy"
    assert preview_url("https://t.me/s/haminhappy/") == "https://t.me/s/haminhappy"
    with pytest.raises(UnsupportedSource):
        preview_url("https://example.org/s/canal")


def test_messages_become_items_with_official_link():
    items = parse_channel(fixture_text("telegram/channel.html"))
    # La photo sans texte est ignorée ; deux messages restent.
    assert len(items) == 2
    csc = items[0]
    assert csc.title == "🎓 Bourse du gouvernement chinois 2027 (CSC)"
    # Le lien externe passe avant le lien du message et le lien vers le canal.
    assert csc.url == "https://haminehappy.fr/bourse-csc-2027/"
    assert csc.extra.startswith("2026-12-02 · Licence, master et doctorat")
    assert "15 mars 2027" in csc.extra
    # Sans lien externe : le lien du message lui-même.
    assert items[1].url == "https://t.me/exemple/103"


async def test_collector_reads_preview_page_politely():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=fixture_text("telegram/channel.html"))

    src = make_source(id="tg-exemple", methode="telegram", url="https://t.me/exemple")
    async with make_client(handler) as client:
        result = await get_collector("telegram")(src, client)
    assert seen == ["https://t.me/robots.txt", "https://t.me/s/exemple"]
    assert result.kind == "items" and len(result.items) == 2
