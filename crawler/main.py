"""Point d'entrée en ligne de commande : python -m crawler.main <commande>."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from crawler import __version__, config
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
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s : %(message)s",
    )
    if args.command is None:
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
