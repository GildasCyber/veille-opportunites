"""Collecteurs : un module par méthode. L'import ci-dessous les enregistre."""

from crawler.collectors import api, html, keyword, rss  # noqa: F401
from crawler.collectors.base import REGISTRY, CollectResult, Item, get_collector

__all__ = ["REGISTRY", "CollectResult", "Item", "get_collector"]
