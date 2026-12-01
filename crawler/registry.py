"""F1 — Chargement du registre des sources et des mots-clés depuis les CSV.

Une ligne invalide est signalée (avec son numéro) mais n'arrête jamais le chargement :
une faute de frappe dans la feuille ne doit pas bloquer toute la veille.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ValidationError

from crawler.models import Keyword, Source


@dataclass
class LoadResult[M]:
    items: list[M] = field(default_factory=list)
    skipped_inactive: int = 0
    errors: list[str] = field(default_factory=list)


def _format_error(line: int, row_id: str, exc: ValidationError) -> str:
    details = "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'ligne'} : {e['msg']}" for e in exc.errors()
    )
    return f"ligne {line} ({row_id or 'sans id'}) ignorée — {details}"


def _load[M: BaseModel](path: Path, model: type[M]) -> LoadResult[M]:
    result: LoadResult[M] = LoadResult()
    seen: set[str] = set()
    # utf-8-sig : accepte aussi un CSV exporté par Excel avec un BOM en tête.
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for line, row in enumerate(reader, start=2):  # ligne 1 = en-têtes
            row = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            if not any(row.values()):
                continue
            row_id = row.get("id", "")
            try:
                item = model.model_validate(row)
            except ValidationError as exc:
                result.errors.append(_format_error(line, row_id, exc))
                continue
            if item.id in seen:
                result.errors.append(f"ligne {line} ({row_id}) ignorée — id en double")
                continue
            seen.add(item.id)
            if not item.actif:
                result.skipped_inactive += 1
                continue
            result.items.append(item)
    return result


def load_sources(path: Path) -> LoadResult[Source]:
    """Lit sources.csv ; les sources `actif = non` sont écartées."""
    return _load(path, Source)


def load_keywords(path: Path) -> LoadResult[Keyword]:
    """Lit keywords.csv ; les mots-clés `actif = non` sont écartés."""
    return _load(path, Keyword)
