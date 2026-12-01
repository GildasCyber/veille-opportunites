"""Ordonnanceur (F2) : quelles sources et quelles requêtes vérifier à ce run.

Une source est « due » si elle n'a jamais été vérifiée, ou si sa dernière vérification
date de plus de `frequence_min`. Une petite marge évite de rater une source de 15 min
quand GitHub lance le run avec un peu d'avance ou de retard.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from crawler.models import Source

SLACK = timedelta(minutes=3)


def is_due(source: Source, last_checked: datetime | None, now: datetime) -> bool:
    if last_checked is None:
        return True
    return now - last_checked + SLACK >= timedelta(minutes=source.frequence_min)


def select_sources(
    sources: Iterable[Source],
    last_checked: dict[str, datetime | None],
    now: datetime,
    speeds: Iterable[str],
    priorities: Iterable[str],
    only: Iterable[str] = (),
    force: bool = False,
    supported: Iterable[str] | None = None,
) -> list[Source]:
    """Sources à vérifier pendant ce run.

    `only` restreint à quelques id (test manuel) ; `force` ignore la fréquence ;
    `supported` liste les méthodes qui ont un collecteur : les autres (navigateur, mail…)
    attendent leur version, sans compter comme une erreur.
    """
    speeds, priorities, only = set(speeds), set(priorities), set(only)
    methods = set(supported) if supported is not None else None
    chosen = []
    for src in sources:
        if methods is not None and src.methode not in methods and not only:
            continue
        if only:
            if src.id not in only:
                continue
        elif src.vitesse not in speeds or src.priorite not in priorities:
            continue
        if force or only or is_due(src, last_checked.get(src.id), now):
            chosen.append(src)
    return chosen


def rotate(sources: Iterable[Source], last_checked: dict[str, datetime | None],
           limit: int) -> list[Source]:
    """Garde au plus `limit` sources, les moins récemment vérifiées d'abord (roulement).

    Sert aux requêtes par mots-clés : elles sont nombreuses et partagent souvent un même
    site (1 requête / 5 s), donc on en interroge une partie à chaque run, à tour de rôle.
    """
    never = datetime.min.replace(tzinfo=None)

    def key(src: Source) -> datetime:
        last = last_checked.get(src.id)
        return last.replace(tzinfo=None) if last else never

    return sorted(sources, key=key)[:limit]
