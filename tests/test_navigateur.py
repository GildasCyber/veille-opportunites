"""Collecteur `navigateur` : navigateur simulé, jamais Internet ni vrai Chrome."""

from datetime import UTC, datetime

import httpx
import pytest

from crawler.collectors import navigateur, supported_methods
from crawler.http import FetchError
from crawler.pipeline import run
from crawler.storage import Storage
from tests.conftest import FakeClock, make_client, make_source

COURSES = """<html><body><main><h1>Find Training</h1>
<div class="card">Fundamentals of Accelerated Computing with CUDA Python · Free</div>
<div class="card">Building RAG Agents with LLMs · Free</div>
</main></body></html>"""
SETTINGS = {"run": {"priorities": ["v1"], "time_budget_s": 30}}


class FakeBrowser:
    def __init__(self, html: str = COURSES) -> None:
        self.html = html
        self.calls: list[tuple[str, str | None, str]] = []

    async def __call__(self, url: str, wait_for: str | None, user_agent: str) -> str:
        self.calls.append((url, wait_for, user_agent))
        return self.html


def robots(body: str = "User-agent: *\nAllow: /\n"):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, text=body)

    return handler, seen


@pytest.fixture
def fake_browser(monkeypatch):
    browser = FakeBrowser()
    monkeypatch.setattr(navigateur, "renderer", browser)
    return browser


async def test_renders_page_with_robots_and_user_agent(fake_browser):
    handler, seen = robots()
    src = make_source(methode="navigateur", url="https://www.nvidia.com/en-us/training/x",
                      selecteur="main")
    async with make_client(handler, FakeClock(), user_agent="VeilleBot") as client:
        result = await navigateur.collect_browser(src, client)
    assert result.kind == "page" and "CUDA Python" in result.raw
    assert fake_browser.calls == [("https://www.nvidia.com/en-us/training/x", "main",
                                   "VeilleBot")]
    assert seen == ["/robots.txt"]  # la page elle-même est chargée par le navigateur


async def test_robots_forbidden_means_no_browser(fake_browser):
    handler, _ = robots("User-agent: *\nDisallow: /\n")
    src = make_source(methode="navigateur", url="https://ex.org/courses")
    async with make_client(handler, FakeClock()) as client:
        with pytest.raises(FetchError, match="robots"):
            await navigateur.collect_browser(src, client)
    assert fake_browser.calls == []


async def test_bot_check_page_is_an_error_never_bypassed(fake_browser):
    fake_browser.html = "<html><body><h1>Just a moment...</h1>Checking your browser</body></html>"
    handler, _ = robots()
    async with make_client(handler, FakeClock()) as client:
        with pytest.raises(FetchError, match="anti-robot"):
            await navigateur.collect_browser(make_source(methode="navigateur"), client)


async def test_two_pages_on_same_site_are_spaced(fake_browser):
    handler, _ = robots()
    clock = FakeClock()
    async with make_client(handler, clock) as client:
        await navigateur.collect_browser(make_source(methode="navigateur"), client)
        start = clock.now
        await navigateur.collect_browser(make_source(methode="navigateur"), client)
    assert clock.now - start >= 5


def test_without_playwright_sources_wait(monkeypatch):
    monkeypatch.setattr(navigateur, "available", lambda: False)
    assert "navigateur" not in supported_methods()
    monkeypatch.setattr(navigateur, "available", lambda: True)
    assert "navigateur" in supported_methods()


async def test_pipeline_detects_new_course(fake_browser):
    handler, _ = robots()
    src = make_source(id="dli", methode="navigateur", priorite="v1", vitesse="B",
                      frequence_min=15, mots_declencheurs="")
    now = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([src])
        async with make_client(handler, FakeClock()) as client:
            from tests.test_pipeline import Telegram

            tg = Telegram()
            r1 = await run(db, SETTINGS, client, tg.notifier(), ["B"], now_fn=lambda: now)
            assert r1.checked == 1 and r1.errors == []
            fake_browser.html = COURSES.replace(
                "</main>", '<div class="card">Introduction to Networking · Free</div></main>')
            from datetime import timedelta

            r2 = await run(db, SETTINGS, client, tg.notifier(), ["B"],
                           now_fn=lambda: now + timedelta(minutes=20))
    assert r2.changes == 1
