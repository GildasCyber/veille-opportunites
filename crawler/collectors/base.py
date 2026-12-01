"""Interface commune des collecteurs (F3).

Chaque méthode de collecte est un module qui s'enregistre avec `@register("<methode>")`.
Ajouter une méthode = créer un module et l'importer dans `collectors/__init__.py` ;
les autres collecteurs ne changent pas.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from crawler.http import PoliteClient
from crawler.models import Source


@dataclass(frozen=True)
class Item:
    """Un élément d'une liste (offre d'emploi, entrée de flux, CTF…)."""

    title: str
    url: str
    extra: str = ""  # lieu, dates… : ce qui aide à juger l'élément

    def line(self) -> str:
        parts = [self.title.strip(), self.extra.strip(), self.url.strip()]
        return " | ".join(p for p in parts if p)


@dataclass
class CollectResult:
    """Ce que rapporte un collecteur.

    - `kind="page"` : `raw` contient le HTML ; la zone utile est extraite par detect.py.
    - `kind="items"` : `items` contient la liste d'éléments (flux RSS, API).
    - `not_modified=True` : le serveur a répondu 304, rien n'a changé (F4).
    """

    kind: str
    raw: str = ""
    items: list[Item] = field(default_factory=list)
    not_modified: bool = False
    etag: str | None = None
    last_modified: str | None = None


Collector = Callable[[Source, PoliteClient], Awaitable[CollectResult]]
REGISTRY: dict[str, Collector] = {}


def register(method: str) -> Callable[[Collector], Collector]:
    def deco(func: Collector) -> Collector:
        if method in REGISTRY:
            raise ValueError(f"méthode déjà enregistrée : {method}")
        REGISTRY[method] = func
        return func

    return deco


class UnsupportedSource(Exception):
    """La méthode (ou l'API) de la source n'a pas encore de collecteur."""


def get_collector(method: str) -> Collector:
    try:
        return REGISTRY[method]
    except KeyError:
        raise UnsupportedSource(f"aucun collecteur pour la méthode « {method} »") from None


def filter_items(items: list[Item], words: list[str]) -> list[Item]:
    """Garde les éléments qui contiennent au moins un mot déclencheur (tous si aucun mot).

    Pour une source « liste » (API, RSS), `mots_declencheurs` sert de filtre : sans lui,
    chaque nouvelle offre d'un grand employeur partirait en alerte.
    """
    if not words:
        return items
    lowered = [w.lower() for w in words]
    return [it for it in items if any(w in it.line().lower() for w in lowered)]
