"""Collecteur `motcle` : la recherche par mots-clés en filet (palier 3, section 2).

Chaque ligne active de `config/keywords.csv` devient une « source » le temps du run,
interrogée selon sa colonne `moteur` :

- `gdelt` : API DOC de GDELT (actualité mondiale, gratuite, sans clé), en flux RSS, filtrée
  sur la langue de la ligne ;
- `google_news_rss` : flux RSS de recherche de Google News, dans la langue de la ligne
  (son robots.txt l'interdit aux robots au 1er décembre 2026 : gardé si cela change) ;
- `wordpress_search` : recherche RSS (`?s=…&feed=rss2`) des sites WordPress listés dans
  `settings.yaml` (`keywords.wordpress_sites`) ;
- `google_alerts` : flux RSS d'une alerte Google créée à la main. Son adresse contient un
  identifiant de ton compte : elle vient du secret GOOGLE_ALERTS_FEEDS (une ligne
  « k19=https://www.google.com/alerts/feeds/… » par alerte), jamais du dépôt ni de la base.

Ajouter une requête = ajouter une ligne dans keywords.csv, sans code.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import quote_plus

from crawler.collectors.base import CollectResult, UnsupportedSource, register
from crawler.collectors.rss import parse_feed
from crawler.http import FetchError, PoliteClient
from crawler.models import Keyword, Source

log = logging.getLogger(__name__)

FAMILY = "Recherche par mots-clés"
RELAY_FAMILY = "Sites relais"
ALERTS_ENV = "GOOGLE_ALERTS_FEEDS"
# Adresse affichée et enregistrée à la place du vrai flux Google Alerts (qui est secret).
ALERTS_PLACEHOLDER = "https://www.google.com/alerts"
GOOGLE_NEWS = {
    "fr": "hl=fr&gl=BF&ceid=BF:fr",  # édition Burkina Faso en français
    "en": "hl=en-US&gl=US&ceid=US:en",
}
DEFAULTS: dict[str, Any] = {"frequence_min": 1200, "max_per_run": 25, "recent_days": 7,
                            "wordpress_sites": [], "slow_hosts": ["api.gdeltproject.org"],
                            "slow_per_run": 1}


def keyword_settings(settings: Mapping[str, Any] | None) -> dict[str, Any]:
    return DEFAULTS | dict((settings or {}).get("keywords") or {})


def alerts_feeds(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Lit GOOGLE_ALERTS_FEEDS : « k19=https://… » par ligne (ou séparés par des virgules)."""
    raw = (env if env is not None else os.environ).get(ALERTS_ENV, "")
    feeds = {}
    for part in raw.replace(",", "\n").splitlines():
        key, sep, url = part.partition("=")
        if sep and url.strip().startswith("https://"):
            feeds[key.strip()] = url.strip()
    return feeds


def google_news_url(query: str, lang: str, recent_days: int) -> str:
    q = quote_plus(f"{query} when:{recent_days}d")
    return f"https://news.google.com/rss/search?q={q}&{GOOGLE_NEWS.get(lang, GOOGLE_NEWS['en'])}"


GDELT_LANGS = {"fr": "french", "en": "english"}


def gdelt_url(query: str, lang: str, recent_days: int, max_records: int = 50) -> str:
    """Requête GDELT : les mots entre guillemets restent groupés, la langue filtre."""
    q = query if lang not in GDELT_LANGS else f"{query} sourcelang:{GDELT_LANGS[lang]}"
    return (f"https://api.gdeltproject.org/api/v2/doc/doc?query={quote_plus(q)}"
            f"&mode=artlist&format=rss&timespan={recent_days}d&maxrecords={max_records}"
            f"&sort=datedesc")


def wordpress_url(site: str, query: str) -> str:
    return f"https://{site.strip().strip('/')}/?s={quote_plus(query)}&feed=rss2"


def _source(kw: Keyword, sid: str, url: str, freq: int, famille: str = FAMILY) -> Source:
    return Source(id=sid, organisation=f"Recherche « {kw.requete} »", famille=famille,
                  types=[kw.type] if kw.type else [], url=url, methode="motcle",
                  vitesse="C", frequence_min=freq, priorite="motcle", actif=True,
                  langue=kw.langue, notes=kw.domaine)


def keyword_sources(keywords: Iterable[Keyword], settings: Mapping[str, Any] | None = None,
                    env: Mapping[str, str] | None = None) -> list[Source]:
    """Une source par requête et par site interrogé. Les requêtes inactives sont ignorées."""
    cfg = keyword_settings(settings)
    freq, days = int(cfg["frequence_min"]), int(cfg["recent_days"])
    feeds = alerts_feeds(env)
    out: list[Source] = []
    for kw in keywords:
        if not kw.actif:
            continue
        base = f"kw-{kw.id}".lower()
        if kw.moteur == "gdelt":
            out.append(_source(kw, base, gdelt_url(kw.requete, kw.langue, days), freq))
        elif kw.moteur == "google_news_rss":
            out.append(_source(kw, base, google_news_url(kw.requete, kw.langue, days), freq))
        elif kw.moteur == "wordpress_search":
            for site in cfg["wordpress_sites"]:
                name = site.lower().removeprefix("www.").split(".")[0]
                sid = f"{base}-{name}"
                # Résultats d'un site relais : jamais d'alerte (section 2).
                out.append(_source(kw, sid, wordpress_url(site, kw.requete), freq,
                                   RELAY_FAMILY))
        elif kw.moteur == "google_alerts":
            if kw.id in feeds:
                out.append(_source(kw, base, f"{ALERTS_PLACEHOLDER}#{kw.id}", freq))
            else:
                log.info("Mot-clé %s : aucun flux dans %s, ignoré", kw.id, ALERTS_ENV)
        else:
            log.warning("Mot-clé %s : moteur inconnu « %s », ignoré", kw.id, kw.moteur)
    return out


@register("motcle")
async def collect_keyword(source: Source, client: PoliteClient) -> CollectResult:
    url = source.url
    if url.startswith(ALERTS_PLACEHOLDER):
        key = url.partition("#")[2]
        url = alerts_feeds().get(key, "")
        if not url:
            raise UnsupportedSource(f"flux Google Alerts absent pour {key}")
        try:
            resp = await client.get(url)
        except FetchError as exc:
            # L'adresse du flux est secrète : elle ne doit apparaître ni dans les journaux
            # publics d'Actions, ni dans la base commitée.
            raise FetchError(exc.kind, str(exc).replace(url, source.url),
                             exc.status) from None
    else:
        resp = await client.get(url)
    return CollectResult(kind="items", items=parse_feed(resp.text))
