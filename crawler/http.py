"""Client HTTP poli, commun à tous les collecteurs (N4, N6).

Il garantit, pour chaque requête :
- le respect de robots.txt (lu une fois par site et par run) ;
- au plus 1 requête toutes les 5 s par domaine (robots.txt compris) ;
- un User-Agent qui identifie le projet ;
- 3 tentatives avec attente croissante sur les erreurs réseau, 429 et 5xx.
"""

from __future__ import annotations

import asyncio
import logging
import time
import urllib.robotparser
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}


class FetchError(Exception):
    """Échec de téléchargement ; `kind` vaut robots, http ou reseau."""

    def __init__(self, kind: str, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status


@dataclass
class FetchResult:
    url: str
    status: int
    text: str
    headers: dict[str, str] = field(default_factory=dict)

    def json(self) -> Any:
        import json

        return json.loads(self.text)


@dataclass
class HttpSettings:
    user_agent: str = "VeilleOpportunitesBot/0.1"
    min_interval_per_domain_s: float = 5.0
    timeout_s: float = 20.0
    max_attempts: int = 3
    backoff_base_s: float = 2.0

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> HttpSettings:
        data = data or {}
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


class PoliteClient:
    """À utiliser avec `async with PoliteClient(settings) as client:`.

    `clock` et `sleep` sont injectables pour tester l'espacement sans attendre vraiment.
    """

    def __init__(
        self,
        settings: HttpSettings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.settings = settings or HttpSettings()
        self._clock = clock
        self._sleep = sleep
        self._client = httpx.AsyncClient(
            transport=transport,
            headers={"User-Agent": self.settings.user_agent},
            timeout=self.settings.timeout_s,
            follow_redirects=True,
        )
        self._last_request: dict[str, float] = {}
        self._host_locks: dict[str, asyncio.Lock] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._robots_locks: dict[str, asyncio.Lock] = {}
        self.request_count = 0

    async def __aenter__(self) -> PoliteClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()

    # --- Espacement par domaine --------------------------------------------

    async def _wait_turn(self, host: str, min_interval: float) -> None:
        last = self._last_request.get(host)
        if last is not None:
            delay = last + min_interval - self._clock()
            if delay > 0:
                await self._sleep(delay)
        self._last_request[host] = self._clock()

    async def _send(self, method: str, url: str, headers: dict[str, str] | None) -> httpx.Response:
        host = urlsplit(url).netloc.lower()
        lock = self._host_locks.setdefault(host, asyncio.Lock())
        async with lock:
            interval = max(self.settings.min_interval_per_domain_s, self._crawl_delay(url))
            await self._wait_turn(host, interval)
            self.request_count += 1
            return await self._client.request(method, url, headers=headers)

    # --- robots.txt --------------------------------------------------------

    def _crawl_delay(self, url: str) -> float:
        parts = urlsplit(url)
        parser = self._robots.get(f"{parts.scheme}://{parts.netloc}")
        if parser is None:
            return 0.0
        delay = parser.crawl_delay(self.settings.user_agent)
        return float(delay) if delay else 0.0

    async def _robots_for(self, url: str) -> urllib.robotparser.RobotFileParser | None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        lock = self._robots_locks.setdefault(origin, asyncio.Lock())
        async with lock:
            if origin in self._robots:
                return self._robots[origin]
            parser = urllib.robotparser.RobotFileParser()
            try:
                resp = await self._send("GET", f"{origin}/robots.txt", None)
            except httpx.HTTPError as exc:
                # Prudence : sans robots.txt lisible, on ne visite pas le site pendant ce run.
                log.warning("robots.txt illisible pour %s (%s) : site ignoré", origin, exc)
                parser.disallow_all = True
            else:
                if resp.status_code in (401, 403):
                    parser.disallow_all = True
                elif resp.status_code >= 500:
                    log.warning("robots.txt de %s en erreur %d : site ignoré", origin,
                                resp.status_code)
                    parser.disallow_all = True
                elif resp.status_code >= 400:
                    parser.allow_all = True  # pas de robots.txt = tout est permis
                else:
                    parser.parse(resp.text.splitlines())
            self._robots[origin] = parser
            return parser

    async def allowed(self, url: str) -> bool:
        parser = await self._robots_for(url)
        return parser is None or parser.can_fetch(self.settings.user_agent, url)

    # --- Requête publique --------------------------------------------------

    async def get(self, url: str, headers: dict[str, str] | None = None) -> FetchResult:
        """GET poli. Lève FetchError si interdit par robots.txt ou en échec après 3 essais."""
        if not await self.allowed(url):
            raise FetchError("robots", f"interdit par robots.txt : {url}")
        last_error = ""
        last_status: int | None = None
        for attempt in range(1, self.settings.max_attempts + 1):
            try:
                resp = await self._send("GET", url, headers)
            except httpx.HTTPError as exc:
                last_error = f"erreur réseau : {type(exc).__name__}"
                last_status = None
            else:
                if resp.status_code not in RETRY_STATUSES:
                    if resp.status_code >= 400:
                        raise FetchError("http", f"HTTP {resp.status_code} sur {url}",
                                         resp.status_code)
                    return FetchResult(url=str(resp.url), status=resp.status_code,
                                       text=resp.text, headers=dict(resp.headers))
                last_error = f"HTTP {resp.status_code}"
                last_status = resp.status_code
            if attempt < self.settings.max_attempts:
                wait = self.settings.backoff_base_s * 2 ** (attempt - 1)
                log.info("Essai %d/%d échoué sur %s (%s), nouvel essai dans %.0f s",
                         attempt, self.settings.max_attempts, url, last_error, wait)
                await self._sleep(wait)
        kind = "reseau" if last_status is None else "http"
        raise FetchError(kind, f"{last_error} sur {url} après "
                               f"{self.settings.max_attempts} essais", last_status)
