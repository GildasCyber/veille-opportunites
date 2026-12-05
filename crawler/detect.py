"""F5 — Détection de changements sur la zone utile.

Étapes :
1. extraire la zone utile (sélecteur CSS du registre, sinon zone par défaut) ;
2. normaliser le texte pour ignorer ce qui bouge sans importance (espaces, date du jour,
   compteurs de vues ou de candidats, « il y a 3 heures », lignes qui ne sont qu'une URL) ;
3. calculer une empreinte SHA-256 et comparer avec la capture précédente ;
4. repérer en priorité le passage « fermé → ouvert » : un mot déclencheur absent avant,
   présent maintenant.

Seuls les sélecteurs CSS sont pris en charge (selectolax ne lit pas XPath).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

from selectolax.lexbor import LexborHTMLParser

from crawler.collectors.base import Item

DEFAULT_FALLBACK = "main, [role=main], #main, #content, body"
DEFAULT_STRIP = ["script", "style", "noscript", "nav", "header", "footer", "svg", "iframe",
                 "form"]

MONTHS_EN = ["january", "february", "march", "april", "may", "june", "july", "august",
             "september", "october", "november", "december"]
MONTHS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
             "septembre", "octobre", "novembre", "décembre"]

COUNTER_WORDS = (
    r"views?|vues?|applicants?|applications?|candidat(?:e|ure)?s?|inscrits?|participants?|"
    r"results?|résultats?|jobs?|offres?|followers?|abonnés?|likes?|comments?|commentaires?|"
    r"registrations?|members?|membres?"
)
RE_COUNTER = re.compile(rf"\b\d[\d\s.,  ]*\+?\s*(?:{COUNTER_WORDS})\b", re.IGNORECASE)
RE_RELATIVE = re.compile(
    r"\b(?:il y a\s+\d+\s+\w+|\d+\s+(?:seconds?|minutes?|mins?|hours?|days?|weeks?)\s+ago|"
    r"just now|à l'instant|aujourd'hui|today|yesterday|hier)\b",
    re.IGNORECASE,
)
RE_COPYRIGHT = re.compile(r"(?:©|\(c\)|copyright)\s*\d{4}(?:\s*[-–]\s*\d{4})?", re.IGNORECASE)
RE_SPACES = re.compile(r"\s+")
# Ligne qui n'est qu'une adresse : souvent de la configuration JavaScript, pas du contenu.
RE_URL_ONLY = re.compile(r"^(?:https?:)?//\S+$|^/[\w./?=&%-]+$")
# Ligne d'un seul « mot » de 20 caractères ou plus avec des chiffres : identifiant de
# session ou de requête, différent à chaque chargement.
RE_TOKEN_ONLY = re.compile(r"^(?=\S*\d)\S{20,}$")


def today_patterns(today: date) -> list[str]:
    """Écritures courantes de la date du jour, pour les retirer avant comparaison."""
    d, m, y = today.day, today.month, today.year
    en, fr = MONTHS_EN[m - 1], MONTHS_FR[m - 1]
    return [
        f"{y}-{m:02d}-{d:02d}", f"{d:02d}/{m:02d}/{y}", f"{d}/{m}/{y}", f"{m:02d}/{d:02d}/{y}",
        f"{d} {fr} {y}", f"{d} {en} {y}", f"{en} {d}, {y}", f"{en[:3]} {d}, {y}",
        f"{d} {en[:3]} {y}",
    ]


def normalize_line(line: str, today: date | None = None) -> str:
    line = RE_SPACES.sub(" ", line).strip()
    if not line or RE_URL_ONLY.match(line) or RE_TOKEN_ONLY.match(line):
        return ""
    for pat in today_patterns(today or date.today()):
        # Pas collé à un chiffre : le 5 décembre ne doit pas avaler « 15 December 2026 ».
        line = re.sub(rf"(?<!\d){re.escape(pat)}(?!\d)", "<DATE_DU_JOUR>", line,
                      flags=re.IGNORECASE)
    line = RE_COPYRIGHT.sub("", line)
    line = RE_RELATIVE.sub("<RELATIF>", line)
    line = RE_COUNTER.sub(lambda m: "<N> " + m.group(0).split()[-1], line)
    return line.strip()


def normalize_text(text: str, today: date | None = None) -> str:
    lines = (normalize_line(raw, today) for raw in text.splitlines())
    return "\n".join(line for line in lines if line)


def extract_zone(html: str, selector: str | None = None,
                 fallback: str = DEFAULT_FALLBACK,
                 strip_tags: Iterable[str] = DEFAULT_STRIP) -> str:
    """Renvoie le texte de la zone utile, une ligne par bloc.

    Avec un sélecteur : tous les éléments qui y correspondent, mis bout à bout.
    Sans sélecteur (ou s'il ne trouve rien) : le premier élément de la liste de repli
    qui existe, essayée dans l'ordre (main, puis #content…, puis body).
    """
    tree = LexborHTMLParser(html)
    for tag in strip_tags:
        for node in tree.css(tag):
            node.decompose()
    if selector:
        nodes = tree.css(selector)
        if nodes:
            return "\n".join(n.text(separator="\n", strip=True) for n in nodes)
    for candidate in (c.strip() for c in fallback.split(",")):
        node = tree.css_first(candidate)
        if node is not None:
            return node.text(separator="\n", strip=True)
    return ""


def items_to_text(items: Iterable[Item]) -> str:
    """Liste d'éléments -> texte stable (trié, sans doublon) : l'ordre d'une API ne compte pas."""
    return "\n".join(sorted({it.line() for it in items}))


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Change:
    """Résultat de la comparaison avec la capture précédente."""

    first_seen: bool  # aucune capture avant : on enregistre une référence, sans alerte
    changed: bool
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    opened: list[str] = field(default_factory=list)  # mots déclencheurs apparus

    @property
    def should_alert(self) -> bool:
        return self.changed and not self.first_seen and bool(self.added or self.opened)

    def excerpt(self, max_chars: int = 600) -> str:
        """Lignes ajoutées, coupées proprement pour tenir dans un message."""
        out: list[str] = []
        total = 0
        for line in self.added:
            if total + len(line) > max_chars:
                rest = len(self.added) - len(out)
                out.append(f"… (+{rest} ligne{'s' if rest > 1 else ''})")
                break
            out.append(line)
            total += len(line) + 1
        return "\n".join(out)


def _present(word: str, text: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(word.lower())}(?!\w)", text.lower()) is not None


def compare(previous: str | None, current: str, triggers: Iterable[str] = ()) -> Change:
    """Compare deux textes normalisés ligne par ligne.

    Seules les lignes ajoutées déclenchent une alerte : une offre retirée n'est pas
    une opportunité. Un mot déclencheur qui apparaît signale une ouverture probable.
    """
    if previous is None:
        return Change(first_seen=True, changed=False)
    if fingerprint(previous) == fingerprint(current):
        return Change(first_seen=False, changed=False)
    old_lines = set(previous.splitlines())
    new_lines = current.splitlines()
    added = [line for line in new_lines if line not in old_lines]
    new_set = set(new_lines)
    removed = [line for line in previous.splitlines() if line not in new_set]
    opened = [w for w in triggers if _present(w, current) and not _present(w, previous)]
    return Change(first_seen=False, changed=True, added=added, removed=removed, opened=opened)
