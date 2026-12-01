"""F8 — Dédoublonnage : une même opportunité vue sur plusieurs sources = une seule fiche.

Deux étapes :
1. même URL normalisée -> même identifiant (crawler/urls.py) : c'est la même fiche ;
2. sinon, organisation et titre proches (rapidfuzz), mais seulement entre deux sources
   différentes : sur un même site, deux URL différentes sont deux offres différentes
   (« Security Engineer, Cloud » et « Security Engineer, Detection »).

La fiche gardée conserve sa date et sa source de première détection (pour mesurer
l'avance sur les sites relais). Si la première vue venait d'un site relais, le lien
officiel le remplace dès qu'une source officielle publie la même opportunité.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from rapidfuzz import fuzz

from crawler.classify import fold
from crawler.models import Opportunity
from crawler.storage import Storage

TITLE_THRESHOLD = 90  # similarité minimale des titres (0 à 100)
ORG_THRESHOLD = 90
LOOKBACK_DAYS = 180  # on ne compare qu'aux fiches vues dans les 6 derniers mois


def same_organisation(a: Opportunity, b: Opportunity) -> bool:
    """Même organisation, ou l'une est citée dans le texte de l'autre (cas des relais)."""
    org_a, org_b = fold(a.organisation), fold(b.organisation)
    if org_a and org_b and fuzz.token_sort_ratio(org_a, org_b) >= ORG_THRESHOLD:
        return True
    text_a, text_b = fold(f"{a.titre} {a.extrait}"), fold(f"{b.titre} {b.extrait}")
    return bool((org_a and org_a in text_b) or (org_b and org_b in text_a))


def title_similarity(a: str, b: str) -> float:
    """Similarité de deux titres, de 0 à 100.

    Les relais ajoutent souvent du texte (« … (Fully Funded) ») : quand les deux titres ont
    au moins 3 mots, un titre contenu dans l'autre compte comme identique. Pour des titres
    courts (« Security Engineer »), on exige qu'ils se ressemblent en entier.
    """
    a, b = fold(a), fold(b)
    if min(len(a.split()), len(b.split())) >= 3:
        return fuzz.token_set_ratio(a, b)
    return fuzz.token_sort_ratio(a, b)


def is_duplicate(new: Opportunity, old: Opportunity, threshold: int = TITLE_THRESHOLD) -> bool:
    if new.id == old.id:
        return True
    if new.source_id == old.source_id:
        return False
    title_score = title_similarity(new.titre, old.titre)
    return title_score >= threshold and same_organisation(new, old)


def find_duplicate(new: Opportunity, existing: Iterable[Opportunity],
                   threshold: int = TITLE_THRESHOLD) -> Opportunity | None:
    return next((old for old in existing if is_duplicate(new, old, threshold)), None)


def merge(old: Opportunity, new: Opportunity,
          relay_families: Iterable[str] = ()) -> Opportunity:
    """Complète l'ancienne fiche avec ce que la nouvelle apporte, sans rien perdre."""
    update: dict = {"vu_le": new.vu_le or old.vu_le}
    for key in ("ouverture", "date_limite", "debut", "type", "langue"):
        if not getattr(old, key) and getattr(new, key):
            update[key] = getattr(new, key)
    if old.cout == "inconnu" and new.cout != "inconnu":
        update["cout"] = new.cout
    elig_old, elig_new = old.eligibilite, new.eligibilite
    update["eligibilite"] = elig_old.model_copy(update={
        "regions": list(dict.fromkeys(elig_old.regions + elig_new.regions)),
        "exclus": list(dict.fromkeys(elig_old.exclus + elig_new.exclus)),
        "a_distance": elig_old.a_distance if elig_old.a_distance is not None
        else elig_new.a_distance,
        "age_max": elig_old.age_max or elig_new.age_max,
        "diplome": elig_old.diplome or elig_new.diplome,
    })
    domains = [d for d in dict.fromkeys(old.domaines + new.domaines)
               if d not in ("autre", "informatique")]
    update["domaines"] = domains or old.domaines or new.domaines
    relays = set(relay_families)
    if old.famille in relays and new.famille not in relays:
        # Le lien officiel remplace celui du relais ; la première détection reste.
        update |= {"url": new.url, "source_id": new.source_id,
                   "organisation": new.organisation, "famille": new.famille,
                   "vitesse": new.vitesse, "titre": new.titre}
    return old.model_copy(update=update)


def deduplicate(db: Storage, new: Opportunity, now: datetime,
                relay_families: Iterable[str] = (),
                threshold: int = TITLE_THRESHOLD) -> tuple[Opportunity, bool]:
    """Renvoie (fiche à enregistrer, True si c'est une nouvelle opportunité)."""
    old = db.get_opportunity(new.id)
    if old is None:
        since = (now - timedelta(days=LOOKBACK_DAYS)).isoformat(timespec="seconds")
        old = find_duplicate(new, db.list_opportunities(since=since), threshold)
    if old is None:
        return new, True
    return merge(old, new, relay_families), False
