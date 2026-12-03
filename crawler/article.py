"""Lecture de l'annonce complète pour les fiches venues d'un site relais ou d'une recherche.

Un flux RSS de site relais ne donne que le titre et la date de publication : on ne sait ni
à qui l'offre est ouverte, ni la date limite, ni la langue. Pour ces fiches, on lit la page
de l'annonce, une fois, avec les mêmes règles de politesse que pour les sources (robots.txt,
1 requête toutes les 5 s par site). Les règles (F6) relisent alors le texte complet ; l'IA
résume ensuite ce texte et non plus le seul titre.

Le nombre de pages lues par run est limité (`articles.max_per_run`) : les fiches les mieux
notées passent d'abord, les autres attendent le run suivant.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser

from crawler.classify import Rules, classify_domains
from crawler.detect import extract_zone, normalize_text
from crawler.discover import discovery_settings, find_candidates, known_ats
from crawler.extract import (
    EXCERPT_MAX,
    detect_language,
    extract_cost,
    extract_dates,
    extract_eligibility,
)
from crawler.http import FetchError, PoliteClient
from crawler.models import Opportunity
from crawler.score import apply_score
from crawler.storage import Storage

if TYPE_CHECKING:
    from crawler.pipeline import RunContext

log = logging.getLogger("crawler.run")

READ_KEY = "lu:{}"
# Fiches lues avant la découverte (F12) : relues une fois, seulement pour leurs liens.
LINKS_KEY = "liens:{}"
DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "max_per_run": 8,
    "time_budget_s": 90,
    # Corps de l'article d'abord (WordPress, la plupart des blogs), puis repli.
    "selector": ".entry-content, .post-content, .td-post-content, article, main, "
                "[role=main], #content, body",
    "min_chars": 200,  # en dessous, la page n'a pas d'article lisible (page vide, JS…)
}
OPEN_STATUSES = ["nouveau", "alerté", "à préparer"]


def article_settings(settings: dict[str, Any] | None) -> dict[str, Any]:
    return {**DEFAULTS, **((settings or {}).get("articles") or {})}


def needs_reading(opp: Opportunity, relay_families: set[str], db: Storage) -> bool:
    """Fiche d'un relais ou d'une recherche, avec son propre lien, pas encore lue."""
    return (opp.famille in relay_families and opp.url.startswith(("https://", "http://"))
            and not opp.drapeaux and db.get_state(READ_KEY.format(opp.id)) is None)


def needs_links(opp: Opportunity, db: Storage) -> bool:
    """Annonce déjà lue (avant F12) dont les liens n'ont pas encore été examinés."""
    read = db.get_state(READ_KEY.format(opp.id))
    return (read is not None and not read.startswith("échec")
            and db.get_state(LINKS_KEY.format(opp.id)) is None)


def reread(opp: Opportunity, article: str, rules: Rules) -> Opportunity:
    """Fiche relue avec le texte complet de l'annonce.

    L'éligibilité, les domaines et la langue sont recalculés sur ce texte (le titre seul
    trompait) ; une date ou un coût déjà connus sont gardés. Le résumé est effacé : l'IA
    le refera à partir de l'annonce, plus seulement du titre.
    """
    text = f"{opp.titre}\n{article}"
    dates = extract_dates(text)
    excerpt = f"{opp.extrait}\n{article}"
    if len(excerpt) > EXCERPT_MAX:
        excerpt = excerpt[: EXCERPT_MAX - 1] + "…"
    update: dict[str, Any] = {
        "extrait": excerpt,
        "eligibilite": extract_eligibility(text),
        "domaines": classify_domains(text, rules),
        "langue": detect_language(article, opp.langue),
        "resume": "",
    }
    if opp.cout == "inconnu":
        update["cout"] = extract_cost(text)
    for key in ("ouverture", "date_limite", "debut"):
        if getattr(opp, key) is None and dates.get(key):
            update[key] = dates[key]
    return opp.model_copy(update=update)


def article_links(html: str, base_url: str, selector: str) -> list[str]:
    """Liens du corps de l'article (premier élément trouvé dans la liste de repli)."""
    tree = LexborHTMLParser(html)
    for candidate in (c.strip() for c in selector.split(",")):
        node = tree.css_first(candidate)
        if node is not None:
            return [urljoin(base_url, a.attributes.get("href") or "")
                    for a in node.css("a[href]")]
    return []


async def fetch_article(client: PoliteClient, url: str,
                        cfg: dict[str, Any]) -> tuple[str, list[str]]:
    """Texte du corps de l'annonce et ses liens (pour la découverte de sources, F12)."""
    result = await client.get(url)
    zone = extract_zone(result.text, None, cfg["selector"])
    return normalize_text(zone), article_links(result.text, result.url, cfg["selector"])


def discover(db: Storage, opp: Opportunity, links: list[str], known: set[str],
             ctx: RunContext) -> int:
    """F12 : les sites cités par l'annonce qui ne sont pas au registre deviennent candidats."""
    cfg = discovery_settings(ctx.settings)
    if not cfg["enabled"]:
        return 0
    at = ctx.now.isoformat(timespec="seconds")
    found = find_candidates(links, opp.url, known, cfg["ignore_domains"])
    for c in found:
        db.record_candidate(c.domaine, c.url, c.methode, c.csv_line(opp.titre), opp.titre, at)
    return len(found)


async def read_articles(db: Storage, client: PoliteClient, ctx: RunContext) -> int:
    """Lit l'annonce complète des fiches relais pas encore lues. Renvoie le nombre lu."""
    cfg = article_settings(ctx.settings)
    if not cfg["enabled"]:
        return 0
    relays = ctx.relay_families
    registry = db.get_sources()
    known = set(ctx.known_domains) | known_ats(s.url for s in registry)
    waiting = [o for o in db.list_opportunities(statuses=OPEN_STATUSES)
               if needs_reading(o, relays, db)]
    waiting.sort(key=lambda o: -o.score)
    budget = int(cfg["max_per_run"])
    todo = waiting[:budget]
    if len(todo) < budget and discovery_settings(ctx.settings)["enabled"]:
        # Budget restant : les fiches lues avant la découverte, pour leurs liens seulement.
        older = [o for o in db.list_opportunities(statuses=OPEN_STATUSES)
                 if o.famille in relays and needs_links(o, db)]
        todo += older[: budget - len(todo)]
    done = 0

    async def one(opp: Opportunity) -> None:
        nonlocal done
        at = ctx.now.isoformat(timespec="seconds")
        links_only = db.get_state(READ_KEY.format(opp.id)) is not None
        try:
            article, links = await fetch_article(client, opp.url, cfg)
        except FetchError as exc:
            log.info("Annonce %s non lue : %s", opp.short_id, exc)
            db.set_state(LINKS_KEY.format(opp.id), f"échec {at}")
            if not links_only:
                db.set_state(READ_KEY.format(opp.id), f"échec {at}")
            return
        db.set_state(LINKS_KEY.format(opp.id), at)
        discover(db, opp, links, known, ctx)
        if links_only:
            return
        db.set_state(READ_KEY.format(opp.id), at)
        if len(article) < int(cfg["min_chars"]):
            return
        fresh = reread(opp, article, ctx.rules)
        db.save_opportunity(apply_score(fresh, ctx.now.date(), ctx.known_domains,
                                        ctx.settings.get("score")))
        done += 1

    tasks = [asyncio.create_task(one(o)) for o in todo]
    if tasks:
        _, pending = await asyncio.wait(tasks, timeout=float(cfg["time_budget_s"]))
        for task in pending:
            task.cancel()
    if done or waiting:
        log.info("Annonces lues en entier : %d (%d restent)", done, len(waiting) - done)
    return done
