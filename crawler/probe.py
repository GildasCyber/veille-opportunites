"""Tester des sources sans rien enregistrer : utile avant d'ajouter une ligne au registre.

Pour chaque source : robots.txt, téléchargement, zone utile extraite, et un aperçu.
Rien n'est écrit dans la base et aucune alerte n'est envoyée.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from crawler.collectors import get_collector
from crawler.collectors.base import UnsupportedSource
from crawler.collectors.navigateur import close_browser
from crawler.http import FetchError, NotModified, PoliteClient
from crawler.models import Source
from crawler.pipeline import build_text


@dataclass
class ProbeResult:
    source_id: str
    ok: bool
    status: str
    lines: int = 0
    preview: str = ""


async def probe_source(source: Source, client: PoliteClient,
                       settings: dict[str, Any]) -> ProbeResult:
    try:
        result = await get_collector(source.methode)(source, client)
        text = build_text(source, result, settings.get("detection", {}))
    except NotModified:
        return ProbeResult(source.id, True, "inchangé (304)")
    except (FetchError, UnsupportedSource) as exc:
        return ProbeResult(source.id, False, str(exc))
    except Exception as exc:  # aperçu : on rapporte, on ne plante pas
        return ProbeResult(source.id, False, f"erreur inattendue ({type(exc).__name__})")
    lines = text.splitlines()
    if not lines and result.kind == "page":
        return ProbeResult(source.id, False, "zone utile vide")
    preview = " ⏎ ".join(lines[:5])[:300]
    return ProbeResult(source.id, True, "ok", len(lines), preview)


async def probe(sources: list[Source], client: PoliteClient,
                settings: dict[str, Any]) -> list[ProbeResult]:
    try:
        return list(await asyncio.gather(*(probe_source(s, client, settings) for s in sources)))
    finally:
        await close_browser()


def to_markdown(results: list[ProbeResult]) -> str:
    rows = ["| Source | Résultat | Lignes | Aperçu |", "| --- | --- | --- | --- |"]
    for r in results:
        mark = "✅" if r.ok else "❌"
        preview = r.preview.replace("|", "\\|")
        rows.append(f"| `{r.source_id}` | {mark} {r.status} | {r.lines} | {preview} |")
    return "\n".join(rows)


def to_annotation(results: list[ProbeResult]) -> str:
    """Une seule annotation GitHub avec tous les résultats : lisible par l'API des checks,
    même quand le résumé du run (GITHUB_STEP_SUMMARY) ne l'est pas."""
    ok = sum(r.ok for r in results)
    lines = [f"{ok}/{len(results)} sources OK"]
    lines += [f"{'OK' if r.ok else 'ÉCHEC'} {r.source_id} : {r.status} ({r.lines} lignes)"
              for r in results]
    body = "\n".join(lines)
    # Échappement imposé par GitHub pour les commandes de workflow.
    body = body.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::notice title=Probe des sources::{body}"
