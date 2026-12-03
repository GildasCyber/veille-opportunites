"""Collecteur `navigateur` : pages qui n'affichent leur contenu qu'avec JavaScript.

Le collecteur `html` ne lit que le HTML envoyé par le serveur ; sur ces sites (cours
gratuits NVIDIA, Cisco NetAcad, plateformes de bug bounty…), il ne trouve qu'une page vide.
Ici, un vrai navigateur (Chrome sans fenêtre, piloté par Playwright) ouvre la page, attend
que le JavaScript ait affiché la liste, puis rend le HTML : detect.py en extrait la zone
utile comme pour une page ordinaire.

Mêmes règles de politesse : robots.txt et 1 chargement toutes les 5 s par site (via le
client poli) ; images, polices et vidéos ne sont pas téléchargées. Une page de vérification
anti-robot (captcha, « Just a moment… ») est une erreur : on ne la contourne jamais.

Playwright est une dépendance facultative (`pip install ".[browser]"`). Sans lui, les
sources `navigateur` sont simplement ignorées, comme une méthode pas encore disponible.
Sur GitHub Actions, le navigateur Chrome déjà installé sur la machine est utilisé
(`BROWSER_CHANNEL=chrome`) : rien à télécharger.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import re
from collections.abc import Awaitable, Callable
from typing import Any

from crawler.collectors.base import CollectResult, UnsupportedSource, register
from crawler.http import FetchError, PoliteClient
from crawler.models import Source

log = logging.getLogger("crawler.run")

METHOD = "navigateur"
TIMEOUT_MS = 30_000
SETTLE_MS = 2_500  # après le chargement, le temps que la liste s'affiche
MAX_PAGES_AT_ONCE = 2
BLOCKED_RESOURCES = {"image", "media", "font"}
RE_BOT_CHECK = re.compile(
    r"just a moment\.\.\.|checking your browser|verify you are human|"
    r"cf-challenge|captcha|access denied|attention required", re.IGNORECASE)

Renderer = Callable[[str, str | None, str], Awaitable[str]]


def available() -> bool:
    """Playwright est-il installé ? Sinon les sources `navigateur` attendent."""
    return importlib.util.find_spec("playwright") is not None


class _Browser:
    """Un seul navigateur par run, ouvert au premier besoin, fermé à la fin du run."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._slots = asyncio.Semaphore(MAX_PAGES_AT_ONCE)
        self._pw: Any = None
        self._browser: Any = None

    async def _ensure(self) -> Any:
        async with self._lock:
            if self._browser is None:
                from playwright.async_api import async_playwright

                self._pw = await async_playwright().start()
                options: dict[str, Any] = {"headless": True}
                if channel := os.environ.get("BROWSER_CHANNEL"):
                    options["channel"] = channel
                elif path := os.environ.get("BROWSER_PATH"):
                    options["executable_path"] = path
                self._browser = await self._pw.chromium.launch(**options)
            return self._browser

    async def render(self, url: str, wait_for: str | None, user_agent: str) -> str:
        browser = await self._ensure()
        async with self._slots:
            context = await browser.new_context(user_agent=user_agent, locale="en-US")
            try:
                page = await context.new_page()

                async def skip_heavy(route: Any) -> None:
                    if route.request.resource_type in BLOCKED_RESOURCES:
                        await route.abort()
                    else:
                        await route.continue_()

                await page.route("**/*", skip_heavy)
                response = await page.goto(url, wait_until="domcontentloaded",
                                           timeout=TIMEOUT_MS)
                if response is not None and response.status >= 400:
                    raise FetchError("http", f"HTTP {response.status} sur {url}",
                                     response.status)
                if wait_for:
                    try:
                        await page.wait_for_selector(wait_for, timeout=TIMEOUT_MS / 2)
                    except Exception:  # noqa: BLE001 — la zone vide sera signalée plus loin
                        log.info("%s : sélecteur « %s » absent après attente", url, wait_for)
                await page.wait_for_timeout(SETTLE_MS)
                return await page.content()
            finally:
                await context.close()

    async def close(self) -> None:
        async with self._lock:
            if self._browser is not None:
                await self._browser.close()
                await self._pw.stop()
            self._browser = self._pw = None


BROWSER = _Browser()
# Remplaçable dans les tests : jamais de vrai navigateur ni d'Internet.
renderer: Renderer | None = None


def looks_like_bot_check(html: str) -> bool:
    """Page de vérification anti-robot au lieu du contenu : courte et avec ces mots."""
    text = re.sub(r"<[^>]+>", " ", html)
    return len(text.split()) < 400 and bool(RE_BOT_CHECK.search(text))


@register(METHOD)
async def collect_browser(source: Source, client: PoliteClient) -> CollectResult:
    if renderer is None and not available():
        raise UnsupportedSource("Playwright n'est pas installé (pip install \".[browser]\")")
    render = renderer or BROWSER.render
    await client.polite_turn(source.url)
    try:
        html = await render(source.url, source.selecteur, client.settings.user_agent)
    except FetchError:
        raise
    except Exception as exc:  # délai dépassé, page plantée…
        raise FetchError("reseau", f"navigateur : {type(exc).__name__} sur {source.url}") \
            from None
    if looks_like_bot_check(html):
        raise FetchError("robots", "page de vérification anti-robot : site ignoré "
                                   "(aucun contournement)")
    return CollectResult(kind="page", raw=html)


async def close_browser() -> None:
    await BROWSER.close()
