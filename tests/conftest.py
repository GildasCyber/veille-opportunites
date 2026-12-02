"""Outils partagés par les tests : horloge simulée et faux serveur HTTP."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from crawler.http import HttpSettings, PoliteClient
from crawler.models import Source

FIXTURES = Path(__file__).parent / "fixtures"


class FakeClock:
    """Horloge qui avance seulement quand on « dort » : les tests restent instantanés."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


Handler = Callable[[httpx.Request], httpx.Response]


def make_client(handler: Handler, clock: FakeClock | None = None,
                **settings: object) -> PoliteClient:
    clock = clock or FakeClock()
    return PoliteClient(HttpSettings(**settings), transport=httpx.MockTransport(handler),
                        clock=clock, sleep=clock.sleep)


def make_source(**kw: object) -> Source:
    base: dict[str, object] = dict(id="ex", organisation="Exemple", url="https://ex.org/page",
                                   methode="html", vitesse="B", frequence_min=30,
                                   priorite="v0")
    base.update(kw)
    return Source.model_validate(base)


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture(autouse=True)
def _no_ai_pause(monkeypatch):
    """Pas d'attente entre deux appels IA simulés."""
    from crawler import extract_ai

    monkeypatch.setitem(extract_ai.DEFAULTS, "min_interval_s", 0)
