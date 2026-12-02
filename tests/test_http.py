import httpx
import pytest

from crawler.http import FetchError
from tests.conftest import make_client

ROBOTS_BLOCK_PRIVATE = "User-agent: *\nDisallow: /private\n"


def site(routes: dict[str, httpx.Response], log: list[str] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if log is not None:
            log.append(request.url.path)
        return routes.get(request.url.path, httpx.Response(404))
    return handler


async def test_user_agent_is_sent():
    seen = {}

    def handler(request):
        seen["ua"] = request.headers["user-agent"]
        return httpx.Response(200, text="ok")

    async with make_client(handler, user_agent="TestBot/1 (+https://x)") as client:
        await client.get("https://ex.org/")
    assert seen["ua"] == "TestBot/1 (+https://x)"


async def test_robots_disallow_is_respected():
    calls: list[str] = []
    handler = site({"/robots.txt": httpx.Response(200, text=ROBOTS_BLOCK_PRIVATE),
                    "/private/page": httpx.Response(200, text="secret")}, calls)
    async with make_client(handler) as client:
        with pytest.raises(FetchError) as exc:
            await client.get("https://ex.org/private/page")
    assert exc.value.kind == "robots"
    assert "/private/page" not in calls  # la page n'est jamais demandée


async def test_missing_robots_allows_everything():
    handler = site({"/page": httpx.Response(200, text="ok")})
    async with make_client(handler) as client:
        assert (await client.get("https://ex.org/page")).text == "ok"


async def test_robots_forbidden_counts_as_absent_rfc9309():
    handler = site({"/robots.txt": httpx.Response(403), "/page": httpx.Response(200, text="ok")})
    async with make_client(handler) as client:
        assert (await client.get("https://ex.org/page")).text == "ok"


async def test_robots_server_error_blocks_site():
    handler = site({"/robots.txt": httpx.Response(503), "/page": httpx.Response(200)})
    async with make_client(handler) as client:
        with pytest.raises(FetchError) as exc:
            await client.get("https://ex.org/page")
    assert "par prudence" in str(exc.value)


async def test_robots_is_read_once_per_site():
    calls: list[str] = []
    handler = site({"/robots.txt": httpx.Response(200, text=""),
                    "/a": httpx.Response(200), "/b": httpx.Response(200)}, calls)
    async with make_client(handler) as client:
        await client.get("https://ex.org/a")
        await client.get("https://ex.org/b")
    assert calls.count("/robots.txt") == 1


async def test_five_seconds_between_requests_same_domain(clock):
    handler = site({"/a": httpx.Response(200), "/b": httpx.Response(200)})
    async with make_client(handler, clock) as client:
        await client.get("https://ex.org/a")  # robots.txt + /a
        await client.get("https://ex.org/b")
    # 3 requêtes au même domaine : 2 attentes de 5 s
    assert clock.sleeps == [5.0, 5.0]


async def test_no_wait_between_different_domains(clock):
    handler = site({"/": httpx.Response(200)})
    async with make_client(handler, clock) as client:
        await client.get("https://a.org/")
        await client.get("https://b.org/")
    assert clock.sleeps == [5.0, 5.0]  # une seule attente par domaine (robots -> page)


async def test_crawl_delay_longer_than_default_is_honoured(clock):
    handler = site({"/robots.txt": httpx.Response(200, text="User-agent: *\nCrawl-delay: 10\n"),
                    "/a": httpx.Response(200)})
    async with make_client(handler, clock) as client:
        await client.get("https://ex.org/a")
    assert clock.sleeps == [10.0]


async def test_server_error_is_retried_three_times_with_backoff(clock):
    calls: list[str] = []
    handler = site({"/robots.txt": httpx.Response(404), "/a": httpx.Response(500)}, calls)
    async with make_client(handler, clock, min_interval_per_domain_s=0) as client:
        with pytest.raises(FetchError) as exc:
            await client.get("https://ex.org/a")
    assert calls.count("/a") == 3
    assert exc.value.kind == "http"
    assert clock.sleeps == [2.0, 4.0]  # attente croissante


async def test_retry_then_success():
    attempts = {"n": 0}

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        attempts["n"] += 1
        return httpx.Response(503) if attempts["n"] == 1 else httpx.Response(200, text="ok")

    async with make_client(handler) as client:
        assert (await client.get("https://ex.org/a")).text == "ok"


async def test_client_error_is_not_retried():
    calls: list[str] = []
    handler = site({"/a": httpx.Response(410)}, calls)
    async with make_client(handler) as client:
        with pytest.raises(FetchError) as exc:
            await client.get("https://ex.org/a")
    assert calls.count("/a") == 1
    assert exc.value.status == 410


async def test_network_error_is_reported():
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        raise httpx.ConnectError("boom")

    async with make_client(handler) as client:
        with pytest.raises(FetchError) as exc:
            await client.get("https://ex.org/a")
    assert exc.value.kind == "reseau"


async def test_domain_interval_override(clock):
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text="ok")

    async with make_client(handler, clock, domain_intervals={"slow.org": 15}) as client:
        await client.get("https://slow.org/a")
        await client.get("https://slow.org/b")
        await client.get("https://fast.org/a")
        await client.get("https://fast.org/b")
    assert 15 in clock.sleeps and 5 in clock.sleeps
