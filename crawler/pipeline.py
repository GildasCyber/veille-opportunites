"""Le run complet : registre → ordonnanceur → collecte → détection → fiches → alerte.

Depuis la v1, chaque changement devient une ou plusieurs fiches (F6 extraction, F7
classement, F8 dédoublonnage, F9 score), et l'alerte dépend du score (section 6) :
immédiate, résumé quotidien ou archive. Une fiche n'est alertée qu'une fois.

Une source en erreur n'arrête jamais le run (N6) : l'erreur est comptée dans la capture
(`echecs_consecutifs`) et notée dans le journal.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from crawler.article import read_articles
from crawler.classify import Rules, classify
from crawler.collectors import get_collector, supported_methods
from crawler.collectors.base import CollectResult, Item, UnsupportedSource, filter_items
from crawler.collectors.keyword import keyword_settings, keyword_sources
from crawler.collectors.navigateur import close_browser
from crawler.dedup import deduplicate
from crawler.detect import (
    DEFAULT_FALLBACK,
    DEFAULT_STRIP,
    Change,
    compare,
    extract_zone,
    fingerprint,
    items_to_text,
    normalize_text,
)
from crawler.extract import (
    EXCERPT_MAX,
    Candidate,
    candidate_from_page,
    candidates_from_items,
    extract,
)
from crawler.extract_ai import SUMMARY_VERSION, AIEnricher
from crawler.http import FetchError, NotModified, PoliteClient, Validators
from crawler.models import Opportunity, Source
from crawler.notify.telegram import TelegramError, TelegramNotifier, format_opportunity
from crawler.scheduler import rotate, select_sources
from crawler.score import alert_level, apply_score
from crawler.storage import Snapshot, Storage
from crawler.urls import registered_domain

log = logging.getLogger("crawler.run")


@dataclass
class RunReport:
    checked: int = 0
    unchanged: int = 0
    changes: int = 0
    baselines: int = 0
    alerts: int = 0
    opportunities: int = 0  # fiches nouvelles ou mises à jour
    digest: int = 0  # fiches gardées pour le résumé quotidien
    excluded: int = 0  # fiches écartées (arnaque, périmée)
    harvested: int = 0  # fiches de l'inventaire initial (offres déjà en ligne)
    errors: list[str] = field(default_factory=list)
    postponed: int = 0

    def summary(self) -> str:
        return (
            f"Run terminé : {self.checked} sources vérifiées, {self.changes} changements, "
            f"{self.opportunities} fiches, {self.alerts} alertes, {self.digest} pour le résumé, "
            f"{self.excluded} écartées, {self.harvested} inventoriées, "
            f"{self.baselines} nouvelles références, "
            f"{len(self.errors)} erreurs, {self.postponed} reportées"
        )


@dataclass
class RunContext:
    """Ce qui est commun à toutes les sources d'un run."""

    settings: dict[str, Any]
    rules: Rules
    known_domains: set[str]
    now: datetime
    ai: AIEnricher | None = None  # résumé et champs manquants (F6, partie IA)

    @property
    def relay_families(self) -> set[str]:
        """Familles qui relaient sans publier : leur lien cède la place au lien officiel (F8)."""
        alerts = self.settings.get("alerts", {})
        return set(alerts.get("relay_families", alerts.get("silent_families", [])))

    @property
    def silent(self) -> set[str]:
        return set(self.settings.get("alerts", {}).get("silent_families", []))

    @property
    def digest_only(self) -> set[str]:
        return set(self.settings.get("alerts", {}).get("digest_only_families", []))

    @property
    def always_immediate(self) -> set[str]:
        return set(self.settings.get("alerts", {}).get("always_immediate", []))


def _parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def build_text(source: Source, result: CollectResult, detection: dict[str, Any]) -> str:
    """Texte normalisé à comparer : zone utile d'une page, ou liste d'éléments filtrée."""
    if result.kind == "page":
        zone = extract_zone(result.raw, source.selecteur,
                            detection.get("fallback_selector", DEFAULT_FALLBACK),
                            detection.get("strip_tags", DEFAULT_STRIP))
        return normalize_text(zone)
    return items_to_text(filter_items(result.items, source.mots_declencheurs))


async def check_source(
    source: Source,
    db: Storage,
    client: PoliteClient,
    notifier: TelegramNotifier,
    ctx: RunContext,
    report: RunReport,
) -> None:
    detection = ctx.settings.get("detection", {})
    now = ctx.now
    snap = db.get_snapshot(source.id) or Snapshot(source.id)
    if snap.etag or snap.last_modified:
        client.validators[source.url] = Validators(snap.etag, snap.last_modified)
    snap.verifie_le = now.isoformat(timespec="seconds")
    report.checked += 1

    try:
        result = await get_collector(source.methode)(source, client)
        text = build_text(source, result, detection)
        # Une page sans texte utile est suspecte ; une liste vide (aucune offre ne
        # correspond aux mots déclencheurs) est normale.
        if not text and result.kind == "page":
            raise FetchError("vide", "zone utile vide (sélecteur à revoir ?)")
    except NotModified:
        report.unchanged += 1
        snap.statut, snap.echecs_consecutifs = "inchangé (304)", 0
        db.save_snapshot(snap)
        return
    except (FetchError, UnsupportedSource) as exc:
        _record_failure(source, snap, str(exc), db, report)
        return
    except Exception as exc:  # une source ne doit jamais faire tomber le run
        _record_failure(source, snap, f"erreur inattendue ({type(exc).__name__})", db, report)
        log.debug("Détail de l'erreur pour %s", source.id, exc_info=True)
        return

    triggers = source.mots_declencheurs if result.kind == "page" else []
    change = compare(snap.contenu_normalise, text, triggers)
    validators = client.validators.get(source.url)

    if change.first_seen:
        report.baselines += 1
        log.info("%s : première capture enregistrée (aucune alerte)", source.id)
    elif change.changed:
        report.changes += 1
        log.info("%s : changement détecté (+%d / -%d lignes%s)", source.id, len(change.added),
                 len(change.removed), ", ouverture probable" if change.opened else "")
        if change.should_alert:
            try:
                await process_change(source, result, change, db, notifier, ctx, report)
            except TelegramError as exc:
                # On garde l'ancienne capture : le changement sera de nouveau traité au run
                # suivant, et la fiche non alertée le sera alors.
                report.errors.append(f"{source.id} : {exc}")
                log.error("%s : %s", source.id, exc)
                snap.statut = "alerte non envoyée"
                db.save_snapshot(snap)
                return
    else:
        report.unchanged += 1

    if needs_harvest(source, db, ctx):
        await harvest(source, result, text, db, ctx, report)

    snap.contenu_normalise = text
    snap.empreinte = fingerprint(text)
    snap.etag = validators.etag if validators else None
    snap.last_modified = validators.last_modified if validators else None
    snap.statut = "ok"
    snap.echecs_consecutifs = 0
    db.save_snapshot(snap)


def new_candidates(source: Source, result: CollectResult, change: Change) -> list[Candidate]:
    """Ce que le changement apporte : les éléments nouveaux d'une liste, ou la page."""
    if result.kind == "page":
        return [candidate_from_page(source, change)]
    added = set(change.added)
    items = filter_items(result.items, source.mots_declencheurs)
    fresh: dict[str, Item] = {it.line(): it for it in items if it.line() in added}
    return candidates_from_items(source, list(fresh.values()))


HARVEST_KEY = "inventaire:{}"


def needs_harvest(source: Source, db: Storage, ctx: RunContext) -> bool:
    """Une source n'a jamais été inventoriée : ses offres déjà en ligne n'ont pas de fiche."""
    cfg = ctx.settings.get("harvest", {})
    return (bool(cfg.get("enabled", True)) and source.id not in ctx.always_immediate
            and source.famille not in ctx.silent
            and db.get_state(HARVEST_KEY.format(source.id)) is None)


async def harvest(source: Source, result: CollectResult, text: str, db: Storage,
                  ctx: RunContext, report: RunReport) -> None:
    """Inventaire initial : une fiche pour chaque offre déjà présente, sans alerte.

    La détection de changement ne voit que les nouveautés ; sans cet inventaire, les
    bourses déjà ouvertes au premier passage n'apparaîtraient jamais. Ces fiches vont
    au tableau de bord (et aux dates limites du résumé), jamais en alerte immédiate.
    """
    cfg = ctx.settings.get("harvest", {})
    if result.kind == "page":
        if not text:
            return
        candidates = [Candidate(source, source.organisation, source.url, text[:EXCERPT_MAX],
                                page_level=True)]
    else:
        items = filter_items(result.items, source.mots_declencheurs)
        candidates = candidates_from_items(source, items[: int(cfg.get("max_items", 30))])
    at = ctx.now.isoformat(timespec="seconds")
    for candidate in candidates:
        opp = build_opportunity(candidate, db, ctx)
        if ctx.ai is not None and not opp.resume:
            opp = await ctx.ai.enrich(opp)
            opp = apply_score(opp, ctx.now.date(), ctx.known_domains,
                              ctx.settings.get("score"))
        if not db.get_opportunity(opp.id):
            opp = opp.model_copy(update={"origine": "inventaire"})
        db.save_opportunity(opp)
        report.harvested += 1
    db.set_state(HARVEST_KEY.format(source.id), at)
    log.info("%s : inventaire initial, %d fiches (sans alerte)", source.id, len(candidates))


# Version de la consigne de résumé utilisée pour les résumés en base.
SUMMARY_VERSION_KEY = "resume_version"


def refresh_summary_version(db: Storage) -> int:
    """Nouvelle consigne de résumé : les résumés des fiches ouvertes sont effacés, une fois,
    pour que l'IA les refasse peu à peu (les mieux notées d'abord). En attendant, la page
    montre l'extrait de l'annonce. Appelé en début de run, avant tout nouveau résumé."""
    if db.get_state(SUMMARY_VERSION_KEY) == SUMMARY_VERSION:
        return 0
    cleared = 0
    for opp in db.list_opportunities(statuses=["nouveau", "alerté", "à préparer"]):
        if opp.resume:
            db.save_opportunity(opp.model_copy(update={"resume": ""}))
            cleared += 1
    db.set_state(SUMMARY_VERSION_KEY, SUMMARY_VERSION)
    if cleared:
        log.info("IA : consigne de résumé v%s, %d résumés à refaire", SUMMARY_VERSION, cleared)
    return cleared


async def summarize_backlog(db: Storage, ctx: RunContext) -> None:
    """Budget IA restant : résumer les fiches ouvertes qui n'en ont pas encore
    (inventaire, fiches d'avant l'IA), les mieux notées d'abord."""
    ai = ctx.ai
    if ai is None or ai.exhausted:
        return
    waiting = [o for o in db.list_opportunities(statuses=["nouveau", "alerté", "à préparer"])
               if not o.resume and o.extrait and not o.drapeaux]
    waiting.sort(key=lambda o: -o.score)
    done = 0
    for opp in waiting:
        if ai.exhausted:
            break
        enriched = await ai.enrich(opp)
        if enriched.resume:
            db.save_opportunity(apply_score(enriched, ctx.now.date(), ctx.known_domains,
                                            ctx.settings.get("score")))
            done += 1
    if done:
        log.info("IA : %d fiches en attente résumées (%d restent)", done, len(waiting) - done)


def build_opportunity(candidate: Candidate, db: Storage, ctx: RunContext) -> Opportunity:
    """F6 → F7 → F8 → F9 : du changement brut à la fiche notée, prête à enregistrer."""
    opp = extract(candidate, ctx.now)
    opp = classify(opp, candidate.source, ctx.rules)
    opp, _ = deduplicate(db, opp, ctx.now, ctx.relay_families)
    return apply_score(opp, ctx.now.date(), ctx.known_domains, ctx.settings.get("score"))


def decide_level(opp: Opportunity, source: Source, change: Change, ctx: RunContext) -> str:
    """Section 6 : niveau d'alerte d'une fiche, avec deux règles en plus du score.

    - un passage « fermé → ouvert » sur une source B est toujours immédiat ;
    - une famille « silencieuse » n'alerte jamais ; une famille « résumé seulement »
      (sites relais, médias, mots-clés) va au plus au résumé quotidien.
    """
    level = alert_level(opp, ctx.settings.get("score"))
    if level == "exclu":
        return level
    if source.famille in ctx.silent:
        return "archive"
    if source.famille in ctx.digest_only:
        return "resume" if level in ("immediat", "resume") else level
    if source.id in ctx.always_immediate or (change.opened and source.vitesse == "B"):
        return "immediat"
    return level


async def process_change(source: Source, result: CollectResult, change: Change, db: Storage,
                         notifier: TelegramNotifier, ctx: RunContext,
                         report: RunReport) -> None:
    sent_at = ctx.now.isoformat(timespec="seconds")
    max_chars = ctx.settings.get("detection", {}).get("excerpt_max_chars", 600)
    for candidate in new_candidates(source, result, change):
        opp = build_opportunity(candidate, db, ctx)
        if ctx.ai is not None and not opp.resume:
            # IA seulement sur une fiche née d'un changement détecté ; puis on renote,
            # car l'IA a pu trouver une date limite ou une éligibilité.
            opp = await ctx.ai.enrich(opp)
            opp = apply_score(opp, ctx.now.date(), ctx.known_domains,
                              ctx.settings.get("score"))
        level = decide_level(opp, source, change, ctx)
        report.opportunities += 1
        if level == "exclu":
            report.excluded += 1
            log.info("%s : fiche %s écartée (%s)", source.id, opp.short_id,
                     "; ".join(opp.drapeaux) or opp.statut)
        elif level == "resume":
            report.digest += 1
        already = db.has_alert(opp.id, "immediat") and source.id not in ctx.always_immediate
        if level == "immediat" and not already:
            db.save_opportunity(opp)  # enregistrée avant l'envoi : rien n'est perdu
            await notifier.send(format_opportunity(opp, change.opened, max_chars))
            db.record_alert(source.id, "telegram", "immediat", sent_at, opp.id)
            if opp.statut == "nouveau":
                opp = opp.model_copy(update={"statut": "alerté"})
            report.alerts += 1
        db.save_opportunity(opp)


def _record_failure(source: Source, snap: Snapshot, reason: str, db: Storage,
                    report: RunReport) -> None:
    snap.echecs_consecutifs += 1
    snap.statut = f"erreur : {reason}"[:300]
    db.save_snapshot(snap)
    report.errors.append(f"{source.id} : {reason}")
    log.warning("%s : %s (échec n° %d)", source.id, reason, snap.echecs_consecutifs)


async def run(
    db: Storage,
    settings: dict[str, Any],
    client: PoliteClient,
    notifier: TelegramNotifier,
    speeds: Iterable[str],
    only: Iterable[str] = (),
    force: bool = False,
    rules: Rules | None = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    ai: AIEnricher | None = None,
) -> RunReport:
    now = now_fn()
    sources = db.get_sources()
    last = {s.id: _parse_time(snap.verifie_le) if (snap := db.get_snapshot(s.id)) else None
            for s in sources}
    run_cfg = settings.get("run", {})
    supported = supported_methods()
    due = select_sources(sources, last, now, speeds, run_cfg.get("priorities", ["v0"]),
                         only=only, force=force, supported=supported)
    waiting = sorted({s.methode for s in sources if s.methode not in supported})
    if waiting:
        log.info("Méthodes sans collecteur pour l'instant (sources ignorées) : %s",
                 ", ".join(waiting))
    # Recherche par mots-clés (palier 3), par roulement :
    # - les moteurs lents (GDELT) : quelques requêtes à chaque run, crawl compris ;
    # - les autres : avec les sources C (daily), au plus `max_per_run`.
    speeds, only = list(speeds), list(only)
    kw_cfg = keyword_settings(settings)
    kw_sources = keyword_sources(db.get_keywords(), settings)
    kw_last = {s.id: _parse_time(snap.verifie_le) if (snap := db.get_snapshot(s.id))
               else None for s in kw_sources}
    due_kw = select_sources(kw_sources, kw_last, now, ["C"], ["motcle"], only=only,
                            force=force)
    if only:
        due += due_kw
    else:
        slow_hosts = set(kw_cfg["slow_hosts"])
        slow = [s for s in due_kw if urlsplit(s.url).hostname in slow_hosts]
        fast = [s for s in due_kw if s not in slow] if "C" in speeds else []
        due += rotate(slow, kw_last, int(kw_cfg["slow_per_run"]))
        due += rotate(fast, kw_last, int(kw_cfg["max_per_run"]))
    log.info("Sources à vérifier : %d (%s)", len(due), ", ".join(s.id for s in due) or "aucune")
    report = RunReport()
    rules = rules or Rules.load()
    ai = ai or AIEnricher(settings.get("ai"), set(rules.types))
    if ai.active:
        refresh_summary_version(db)
        log.info("IA active (%s), %s appels au plus", " → ".join(ai.providers),
                 ai.cfg["max_calls_per_run"])
    ctx = RunContext(settings, rules, {registered_domain(s.url) for s in sources}, now,
                     ai if ai.active else None)
    tasks = [asyncio.create_task(check_source(s, db, client, notifier, ctx, report))
             for s in due]
    if tasks:
        done, pending = await asyncio.wait(tasks, timeout=run_cfg.get("time_budget_s", 270))
        for task in pending:
            task.cancel()
        report.postponed = len(pending)
        if pending:
            log.warning("Budget de temps atteint : %d sources reportées au prochain run",
                        len(pending))
        for task in done:
            if task.exception() is not None:
                report.errors.append(f"erreur interne : {task.exception()!r}")
    await close_browser()
    # Annonces complètes des fiches relais, avant le résumé IA qui s'en sert.
    await read_articles(db, client, ctx)
    if ctx.ai is not None:
        await summarize_backlog(db, ctx)
    if ai.calls:
        log.info("IA : %d appels (%s)", ai.calls,
                 ", ".join(f"{p} {n}" for p, n in ai.stats.items()) or "aucune réponse")
    log.info(report.summary())
    return report
