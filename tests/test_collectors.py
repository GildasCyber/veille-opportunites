import httpx
import pytest

from crawler.collectors import REGISTRY, get_collector
from crawler.collectors.api.lever import with_json_mode
from crawler.collectors.base import Item, UnsupportedSource, filter_items
from tests.conftest import fixture_text, make_client, make_source


def serve(body: str, content_type: str = "text/html"):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        seen.append(str(request.url))
        return httpx.Response(200, text=body, headers={"content-type": content_type})

    return handler, seen


def test_v0_methods_are_registered():
    assert {"rss", "html", "api"} <= set(REGISTRY)


def test_unknown_method_raises():
    with pytest.raises(UnsupportedSource):
        get_collector("navigateur")


async def test_html_returns_raw_page():
    handler, _ = serve("<html><body><main>Bonjour</main></body></html>")
    async with make_client(handler) as client:
        res = await get_collector("html")(make_source(), client)
    assert res.kind == "page"
    assert "Bonjour" in res.raw


async def test_rss_parses_entries():
    handler, _ = serve(fixture_text("feed.xml"), "application/rss+xml")
    async with make_client(handler) as client:
        res = await get_collector("rss")(make_source(methode="rss"), client)
    assert res.kind == "items"
    assert [i.title for i in res.items] == ["Bourse de master en cybersécurité 2027",
                                            "Hackathon IA Afrique"]
    assert res.items[0].url == "https://ex.org/bourse-cyber"


async def test_greenhouse_adapter():
    handler, _ = serve(fixture_text("greenhouse.json"), "application/json")
    src = make_source(methode="api",
                      url="https://boards-api.greenhouse.io/v1/boards/ex/jobs")
    async with make_client(handler) as client:
        res = await get_collector("api")(src, client)
    assert res.items[0] == Item("Security Engineer", "https://job-boards.greenhouse.io/ex/jobs/1",
                                "Remote")


async def test_lever_adapter_adds_json_mode():
    handler, seen = serve(fixture_text("lever.json"), "application/json")
    src = make_source(methode="api", url="https://api.lever.co/v0/postings/ex")
    async with make_client(handler) as client:
        res = await get_collector("api")(src, client)
    assert "mode=json" in seen[0]
    assert res.items[0].title == "Cloud Intern"
    assert "Internship" in res.items[0].extra


def test_with_json_mode_keeps_existing_query():
    assert with_json_mode("https://api.lever.co/v0/postings/ex?team=x") == \
        "https://api.lever.co/v0/postings/ex?team=x&mode=json"


async def test_ctftime_adapter_marks_online_events():
    handler, seen = serve(fixture_text("ctftime.json"), "application/json")
    src = make_source(methode="api", url="https://ctftime.org/api/v1/events/")
    async with make_client(handler) as client:
        res = await get_collector("api")(src, client)
    assert "limit=100" in seen[0]
    assert "online" in res.items[0].extra
    assert "sur place" in res.items[1].extra


async def test_unknown_api_host_raises():
    handler, _ = serve("{}")
    src = make_source(methode="api", url="https://unknown.example/api")
    async with make_client(handler) as client:
        with pytest.raises(UnsupportedSource):
            await get_collector("api")(src, client)


def test_filter_items_by_trigger_words():
    items = [Item("Security Engineer", "u1", "Remote"), Item("Chef", "u2", "Paris"),
             Item("AI Fellow", "u3")]
    assert [i.url for i in filter_items(items, ["remote", "FELLOW"])] == ["u1", "u3"]
    assert filter_items(items, []) == items
