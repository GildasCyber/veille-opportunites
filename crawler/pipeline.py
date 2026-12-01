"""Le run complet de la v0 : registre → ordonnanceur → collecte → détection → alerte.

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

from crawler.collectors import get_collector
from crawler.collectors.base import CollectResult, UnsupportedSource, filter_items
from crawler.detect import (
    DEFAULT_FALLBACK,
    DEFAULT_STRIP,
    compare,
    extract_zone,
    fingerprint,
    items_to_text,
    normalize_text,
)
from crawler.http import FetchError, NotModified, PoliteClient, Validators
from crawler.models import Source
from crawler.notify.telegram import TelegramError, TelegramNotifier, format_alert
from crawler.scheduler import select_sources
from crawler.storage import Snapshot, Storage

log = logging.getLogger("crawler.run")


@dataclass
class RunReport:
    checked: int = 0
    unchanged: int = 0
    changes: int = 0
    baselines: int = 0
    alerts: int = 0
    errors: list[str] = field(default_factory=list)
    postponed: int = 0

    def summary(self) -> str:
        return (
            f"Run terminé : {self.checked} sources vérifiées, {self.changes} changements, "
            f"{self.alerts} alertes, {self.baselines} nouvelles références, "
            f"{len(self.errors)} erreurs, {self.postponed} reportées"
        )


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
    settings: dict[str, Any],
    report: RunReport,
    now: datetime,
) -> None:
    detection = settings.get("detection", {})
    silent = set(settings.get("alerts", {}).get("silent_families", []))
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
        if change.should_alert and source.famille not in silent:
            try:
                await notifier.send(format_alert(source, change,
                                                 detection.get("excerpt_max_chars", 600)))
            except TelegramError as exc:
                # On garde l'ancienne capture : le changement sera de nouveau alerté au run suivant.
                report.errors.append(f"{source.id} : {exc}")
                log.error("%s : %s", source.id, exc)
                snap.statut = "alerte non envoyée"
                db.save_snapshot(snap)
                return
            report.alerts += 1
            db.record_alert(source.id, "telegram", "brut", snap.verifie_le)
    else:
        report.unchanged += 1

    snap.contenu_normalise = text
    snap.empreinte = fingerprint(text)
    snap.etag = validators.etag if validators else None
    snap.last_modified = validators.last_modified if validators else None
    snap.statut = "ok"
    snap.echecs_consecutifs = 0
    db.save_snapshot(snap)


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
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> RunReport:
    now = now_fn()
    sources = db.get_sources()
    last = {s.id: _parse_time(snap.verifie_le) if (snap := db.get_snapshot(s.id)) else None
            for s in sources}
    run_cfg = settings.get("run", {})
    due = select_sources(sources, last, now, speeds, run_cfg.get("priorities", ["v0"]),
                         only=only, force=force)
    log.info("Sources à vérifier : %d (%s)", len(due), ", ".join(s.id for s in due) or "aucune")
    report = RunReport()
    tasks = [asyncio.create_task(check_source(s, db, client, notifier, settings, report, now))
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
    log.info(report.summary())
    return report
