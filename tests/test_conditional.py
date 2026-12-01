import httpx
import pytest

from crawler.http import NotModified, Validators
from crawler.storage import Snapshot, Storage
from tests.conftest import make_client


def etag_site(etag: str = '"v1"', last_modified: str = "Mon, 30 Nov 2026 10:00:00 GMT"):
    received: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        received.append(dict(request.headers))
        if request.headers.get("if-none-match") == etag:
            return httpx.Response(304)
        return httpx.Response(200, text="page", headers={"ETag": etag,
                                                          "Last-Modified": last_modified})

    return handler, received


async def test_validators_are_remembered_after_200():
    handler, _ = etag_site()
    async with make_client(handler) as client:
        await client.get("https://ex.org/a")
        assert client.validators["https://ex.org/a"] == Validators(
            '"v1"', "Mon, 30 Nov 2026 10:00:00 GMT")


async def test_second_request_is_conditional_and_304_raises_not_modified():
    handler, received = etag_site()
    async with make_client(handler) as client:
        await client.get("https://ex.org/a")
        with pytest.raises(NotModified):
            await client.get("https://ex.org/a")
    assert "if-none-match" not in received[0]
    assert received[1]["if-none-match"] == '"v1"'
    assert received[1]["if-modified-since"] == "Mon, 30 Nov 2026 10:00:00 GMT"


async def test_preloaded_validators_from_previous_run():
    handler, received = etag_site()
    async with make_client(handler) as client:
        client.validators["https://ex.org/a"] = Validators('"v1"', None)
        with pytest.raises(NotModified):
            await client.get("https://ex.org/a")
    assert "if-modified-since" not in received[0]


async def test_changed_etag_returns_new_page():
    handler, _ = etag_site(etag='"v2"')
    async with make_client(handler) as client:
        client.validators["https://ex.org/a"] = Validators('"v1"', None)
        res = await client.get("https://ex.org/a")
    assert res.text == "page"
    assert client.validators["https://ex.org/a"].etag == '"v2"'


async def test_no_validators_when_server_gives_none():
    def handler(request):
        return httpx.Response(200, text="x")

    async with make_client(handler) as client:
        await client.get("https://ex.org/a")
    assert "https://ex.org/a" not in client.validators


def test_snapshot_round_trip():
    with Storage(":memory:") as db:
        assert db.get_snapshot("x") is None
        db.save_snapshot(Snapshot("x", "texte", "abc", '"v1"', "date", "2026-12-01", "ok", 0))
        snap = db.get_snapshot("x")
        assert snap is not None and snap.etag == '"v1"'
        db.save_snapshot(Snapshot("x", echecs_consecutifs=2))
        assert db.get_snapshot("x").echecs_consecutifs == 2
