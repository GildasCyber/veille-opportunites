"""Point d'entrée en ligne de commande : python -m crawler.main <commande>."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from crawler import __version__, config
from crawler.classify import Rules
from crawler.collectors.keyword import keyword_sources
from crawler.dashboard.build import build_site
from crawler.http import HttpSettings, PoliteClient
from crawler.logsafe import setup_logging
from crawler.notify.digest import send_digest
from crawler.notify.feedback import read_feedback
from crawler.notify.telegram import TelegramNotifier
from crawler.pipeline import run
from crawler.probe import probe, to_annotation, to_markdown
from crawler.registry import load_keywords, load_sources
from crawler.storage import Storage

log = logging.getLogger("crawler")


def cmd_import_config(args: argparse.Namespace) -> int:
    """F1 : importe sources.csv et keywords.csv dans la base SQLite."""
    sources = load_sources(Path(args.sources))
    keywords = load_keywords(Path(args.keywords))
    for err in sources.errors + keywords.errors:
        log.warning("Registre : %s", err)
    with Storage(args.db) as db:
        n_src = db.sync_sources(sources.items)
        n_kw = db.sync_keywords(keywords.items)
    log.info(
        "Registre importé : %d sources actives (%d inactives ignorées), %d mots-clés, %d erreurs",
        n_src, sources.skipped_inactive, n_kw, len(sources.errors) + len(keywords.errors),
    )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Un run : réimporte le registre, vérifie les sources dues, envoie les alertes."""
    cmd_import_config(args)
    settings = config.load_settings(Path(args.settings))
    speeds = [s.strip().upper() for s in args.speeds.split(",") if s.strip()]
    notifier = TelegramNotifier.from_env()
    if notifier.dry_run:
        log.warning("TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID absent : alertes simulées")

    async def go() -> int:
        async with PoliteClient(HttpSettings.from_dict(settings.get("http"))) as client:
            with Storage(args.db) as db:
                # Retours /postule, /ignore, /prepare reçus depuis le dernier run.
                await read_feedback(db, notifier, datetime.now(UTC))
                report = await run(db, settings, client, notifier, speeds,
                                   only=args.source or [], force=args.force)
        # Une source en erreur ne fait pas échouer le run ; une erreur interne, si.
        return 1 if any(e.startswith("erreur interne") for e in report.errors) else 0

    return asyncio.run(go())


def cmd_digest(args: argparse.Namespace) -> int:
    """Résumé quotidien : fiches 40 à 69, dates limites proches, sources en échec."""
    settings = config.load_settings(Path(args.settings))
    notifier = TelegramNotifier.from_env()

    async def go() -> int:
        with Storage(args.db) as db:
            digest = await send_digest(db, notifier, datetime.now(UTC), settings.get("score"))
        log.info("Résumé envoyé : %d fiches, %d dates limites, %d sources en échec",
                 len(digest.to_review), len(digest.deadlines), len(digest.broken))
        return 0

    return asyncio.run(go())


def cmd_dashboard(args: argparse.Namespace) -> int:
    """Tableau de bord : génère la page statique publiée sur GitHub Pages (section 6)."""
    db_path = Path(args.db)
    if not db_path.exists():
        log.warning("Base %s absente : tableau de bord vide", db_path)
    settings = config.load_settings(Path(args.settings))
    with Storage(db_path) as db:
        index = build_site(db, Path(args.out), datetime.now(UTC),
                           Path(args.static) if args.static else None,
                           settings.get("score") or {}, Rules.load())
    log.info("Tableau de bord écrit dans %s", index)
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    """Teste des sources (par id ou par priorité) sans base ni alerte."""
    settings = config.load_settings(Path(args.settings))
    loaded = load_sources(Path(args.sources))
    wanted = set(args.source or [])
    priorities = {p.strip() for p in args.priority.split(",") if p.strip()}
    candidates = list(loaded.items)
    if "motcle" in priorities or any(w.startswith("kw-") for w in wanted):
        # Les requêtes par mots-clés se testent comme des sources (priorité « motcle »).
        candidates += keyword_sources(load_keywords(Path(args.keywords)).items, settings)
    chosen = [s for s in candidates
              if (s.id in wanted) or (not wanted and s.priorite in priorities)]
    if not chosen:
        log.error("Aucune source à tester (vérifie --source ou --priority)")
        return 2

    async def go() -> list:
        async with PoliteClient(HttpSettings.from_dict(settings.get("http"))) as client:
            return await probe(chosen, client, settings)

    results = asyncio.run(go())
    report = to_markdown(results)
    print(report)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(to_annotation(results))
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as f:
            f.write("## Test des sources\n\n" + report + "\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crawler",
        description="Crawler de veille d'opportunités tech (alertes Telegram).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="journal détaillé")
    parser.add_argument("--db", default=str(config.DB_PATH), help="chemin de la base SQLite")
    sub = parser.add_subparsers(dest="command", metavar="<commande>")

    p_import = sub.add_parser("import-config", help="importer les CSV du registre (F1)")
    p_import.add_argument("--sources", default=str(config.SOURCES_CSV))
    p_import.add_argument("--keywords", default=str(config.KEYWORDS_CSV))
    p_import.set_defaults(func=cmd_import_config)

    p_run = sub.add_parser("run", help="vérifier les sources dues et alerter (F3 à F10)")
    p_run.add_argument("--speeds", default="B", help="vitesses à vérifier, ex. B ou A,C")
    p_run.add_argument("--source", action="append", metavar="ID",
                       help="vérifier seulement cette source (répétable)")
    p_run.add_argument("--force", action="store_true", help="ignorer la fréquence")
    p_run.add_argument("--sources", default=str(config.SOURCES_CSV))
    p_run.add_argument("--keywords", default=str(config.KEYWORDS_CSV))
    p_run.add_argument("--settings", default=str(config.SETTINGS_YAML))
    p_run.set_defaults(func=cmd_run)

    p_digest = sub.add_parser("digest", help="envoyer le résumé quotidien (section 6)")
    p_digest.add_argument("--settings", default=str(config.SETTINGS_YAML))
    p_digest.set_defaults(func=cmd_digest)

    p_dash = sub.add_parser("dashboard", help="générer le tableau de bord (page statique)")
    p_dash.add_argument("--out", default="site", help="dossier de sortie")
    p_dash.add_argument("--static", default="docs",
                        help="dossier dont les pages sont copiées telles quelles (page de test)")
    p_dash.add_argument("--settings", default=str(config.SETTINGS_YAML))
    p_dash.set_defaults(func=cmd_dashboard)

    p_probe = sub.add_parser("probe", help="tester des sources sans rien enregistrer")
    p_probe.add_argument("--source", action="append", metavar="ID")
    p_probe.add_argument("--priority", default="v0",
                         help="sans --source : ces priorités, ex. v0,v1 ou motcle")
    p_probe.add_argument("--keywords", default=str(config.KEYWORDS_CSV))
    p_probe.add_argument("--summary", help="fichier où ajouter le tableau (Markdown)")
    p_probe.add_argument("--sources", default=str(config.SOURCES_CSV))
    p_probe.add_argument("--settings", default=str(config.SETTINGS_YAML))
    p_probe.set_defaults(func=cmd_probe)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    setup_logging(args.verbose)
    if args.command is None:
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
