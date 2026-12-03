"""Collecteurs : un module par méthode. L'import ci-dessous les enregistre."""

from crawler.collectors import api, html, keyword, navigateur, rss, telegram  # noqa: F401
from crawler.collectors.base import REGISTRY, CollectResult, Item, get_collector


def supported_methods() -> set[str]:
    """Méthodes utilisables pendant ce run : `navigateur` seulement si Playwright est là."""
    ready = navigateur.available() or navigateur.renderer is not None
    return {m for m in REGISTRY if m != navigateur.METHOD or ready}


__all__ = ["REGISTRY", "CollectResult", "Item", "get_collector", "supported_methods"]
