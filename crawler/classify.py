"""F7 — Classement : type, famille, vitesse, domaines.

La famille et la vitesse viennent de la source (registre). Le type et les domaines sont
déduits du texte avec les listes de mots de `config/classify.yaml` : ajouter un mot ne
demande aucun changement de code. L'éligibilité est déjà lue par l'extraction (F6).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from crawler.config import CONFIG_DIR
from crawler.models import Opportunity, Source

CLASSIFY_YAML = CONFIG_DIR / "classify.yaml"
MAIN_DOMAINS = ("cyber", "ia", "reseaux", "cloud")
ALL_TYPES = "Toutes"  # valeur de la colonne `types` pour une source généraliste


def fold(text: str) -> str:
    """Minuscules sans accents : « Sécurité » -> « securite »."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _pattern(words: list[str]) -> re.Pattern[str]:
    """Un mot doit commencer et finir sur une frontière de mot (« ia » ≠ « nigeria »).

    Un numéro collé à la fin est accepté (« ICANN89 », « CTF2027 »)."""
    alternatives = sorted({re.escape(fold(w)) for w in words if w}, key=len, reverse=True)
    return re.compile(rf"(?<![a-z0-9])(?:{'|'.join(alternatives)})(?![a-z])")


@dataclass
class Rules:
    types: dict[str, re.Pattern[str]] = field(default_factory=dict)
    domains: dict[str, re.Pattern[str]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict) -> Rules:
        return cls(
            types={name: _pattern(words) for name, words in (data.get("types") or {}).items()},
            domains={name: _pattern(words)
                     for name, words in (data.get("domaines") or {}).items()},
        )

    @classmethod
    def load(cls, path: Path = CLASSIFY_YAML) -> Rules:
        with path.open(encoding="utf-8") as f:
            return cls.from_dict(yaml.safe_load(f) or {})


def _hits(pattern: re.Pattern[str], text: str) -> int:
    return len(pattern.findall(text))


def classify_type(title: str, text: str, source: Source, rules: Rules) -> str:
    """Parmi les types de la source, celui dont les mots apparaissent le plus.

    Le titre compte double. Sans aucun mot trouvé, on garde le premier type de la source.
    Une source « Toutes » (site relais, page de test) peut recevoir n'importe quel type.
    """
    allowed = [t for t in source.types if t != ALL_TYPES]
    candidates = allowed if allowed and ALL_TYPES not in source.types else list(rules.types)
    title_f, text_f = fold(title), fold(text)
    best, best_score = "", 0
    for name in candidates:
        pattern = rules.types.get(name)
        if pattern is None:
            continue
        score = 2 * _hits(pattern, title_f) + _hits(pattern, text_f)
        if score > best_score:
            best, best_score = name, score
    return best or (allowed[0] if allowed else "")


def classify_domains(text: str, rules: Rules) -> list[str]:
    text_f = fold(text)
    found = [d for d in MAIN_DOMAINS if d in rules.domains and rules.domains[d].search(text_f)]
    if found:
        return found
    general = rules.domains.get("informatique")
    return ["informatique"] if general and general.search(text_f) else ["autre"]


def classify(opp: Opportunity, source: Source, rules: Rules) -> Opportunity:
    """Renvoie la fiche avec ses étiquettes (type, famille, vitesse) et ses domaines."""
    text = f"{opp.titre}\n{opp.extrait}"
    return opp.model_copy(update={
        "type": classify_type(opp.titre, text, source, rules),
        "famille": source.famille,
        "vitesse": source.vitesse,
        "domaines": classify_domains(domain_text(text, source), rules),
    })


def domain_text(text: str, source: Source) -> str:
    """Texte lu pour trouver les domaines.

    Le domaine d'une source spécialisée compte aussi (ex. l'organisation ISOC = réseaux).
    Pas celui d'une recherche par mots-clés ni d'un site généraliste (relais) : un article
    trouvé en cherchant « cybersecurity » n'est pas forcément de la cybersécurité.
    """
    if source.methode == "motcle" or ALL_TYPES in source.types:
        return text
    return f"{text}\n{source.organisation}\n{source.notes}"
