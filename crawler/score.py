"""F9 — Score sur 100 et drapeaux anti-arnaque (section 5 du cahier des charges).

Le score additionne quatre critères : éligibilité (40), domaine (25), coût (15) et
urgence (20). Les poids et les seuils sont dans `config/settings.yaml` (clé `score`).

Un drapeau « arnaque » exclut la fiche de toute alerte, quel que soit son score. Un
drapeau « périmée » (date limite passée, édition d'une année antérieure) la marque
expirée, sans l'accuser d'arnaque. Chaque drapeau porte sa raison, en français.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from rapidfuzz import fuzz

from crawler.classify import MAIN_DOMAINS
from crawler.extract import published_date
from crawler.models import Opportunity
from crawler.urls import registered_domain

DEFAULTS: dict[str, Any] = {
    "immediate_threshold": 70,
    "digest_threshold": 40,
    "eligibility": {"admis": 40, "inconnu": 20, "exclu": 0},
    "domain": {"principal": 25, "informatique": 10, "autre": 0},
    "cost": {"gratuit": 15, "partiel": 8, "inconnu": 4, "payant": 0},
    "urgency": {"semaine": 20, "mois": 10, "autre": 5},
    "urgency_days": {"semaine": 7, "mois": 30},
    "lookalike_similarity": 85,
    # Profil (ajout du 2026-12-02, à la demande de l'utilisateur) : priorité à la montée
    # en compétences, et pas d'alerte immédiate pour un poste qui exige de l'expérience.
    "type_bonus": {},
    "experience_penalty": 0,
    # Article de flux sans date limite, publié il y a plus de N jours : sans doute clos.
    "stale_after_days": 60,
    # Titres d'articles de conseils (guides, astuces, listes) : ce ne sont pas des offres.
    "article_titles": [],
}

SCAM = "arnaque"
EXPIRED = "périmée"
ARTICLE = "article"

# Types pour lesquels des frais de dossier sont un signal d'arnaque (une conférence ou
# une certification peut être payante sans être une arnaque).
FEE_SENSITIVE_TYPES = {"Emploi", "Stage", "Bourse d'études", "Fellowship / mentorat",
                       "Volontariat", "Visite / séminaire", ""}
RE_FEES = re.compile(
    r"application fee|processing fee|registration fee|handling fee|visa fee to be paid|"
    r"frais de (?:dossier|traitement|candidature|inscription)|pay (?:a|the) fee",
    re.IGNORECASE)
RE_MESSAGING_ONLY = re.compile(
    r"(?:contact|write|écri(?:vez|re)|send|envoy\w*|join|rejoign\w*|apply|postul\w*)"
    r"[^.\n]{0,40}(?:whatsapp|telegram|\+\d{3}\s?\d{2}\s?\d{2})",
    re.IGNORECASE)
MESSAGING_HOSTS = {"wa.me", "chat.whatsapp.com", "api.whatsapp.com", "t.me", "telegram.me"}
RE_GUARANTEED = re.compile(
    r"guaranteed (?:visa|admission|selection|job|placement)|(?:visa|admission|selection) "
    r"(?:is )?guaranteed|100\s?% (?:guaranteed|success)|visa garanti|admission garantie|"
    r"sélection garantie|emploi garanti|succès garanti",
    re.IGNORECASE)
RE_YEAR = re.compile(r"\b(20\d\d)\b")
RE_ACADEMIC_YEAR = re.compile(r"\b(20\d\d)\s*[/–-]\s*(20\d\d)\b")
ACADEMIC_START_MONTH = 9  # rentrée de septembre


def academic_year_started(title: str, today: date) -> str:
    """« 2026/2027 » dans le titre et rentrée de septembre 2026 passée : les candidatures
    pour cette année sont presque toujours closes. Renvoie « 2026/2027 », sinon « »."""
    for m in RE_ACADEMIC_YEAR.finditer(title):
        first, second = int(m.group(1)), int(m.group(2))
        if second == first + 1 and today >= date(first, ACADEMIC_START_MONTH, 1):
            later = [y for y in map(int, RE_YEAR.findall(title)) if y > second]
            if not later:
                return f"{first}/{second}"
    return ""
RE_EXPERIENCE = re.compile(
    r"\b(?:[2-9]|1\d)\+?\s*(?:-\s*\d+\s*)?(?:years?|yrs?|ans|années)\b(?:\s+of)?[^.\n]{0,40}"
    r"(?:experience|expérience)|\bsenior\b|\bstaff\b|\bprincipal\b|\blead\b|"
    r"\b(?:head|director|directeur|directrice|manager)\b|expérience (?:confirmée|significative)|"
    r"proven (?:track record|experience)|extensive experience",
    re.IGNORECASE)
RE_JUNIOR = re.compile(r"\bjunior\b|entry[- ]level|graduate|new grad|débutant|jeune diplômé|"
                       r"\bintern(?:ship)?\b|\bstage\b|no experience|sans expérience|"
                       r"fellow(?:ship)?|residency|apprenti", re.IGNORECASE)


def advice_article(title: str, patterns: Iterable[str]) -> str | None:
    """Ce qui montre qu'un titre est un article de conseils (« Voici comment… »), sinon None.

    Les motifs (expressions régulières) sont dans `settings.yaml` : `score.article_titles`.
    """
    for pattern in patterns or []:
        if m := re.search(pattern, title, re.IGNORECASE):
            return m.group(0).strip()
    return None


def experience_required(opp: Opportunity) -> str | None:
    """Ce qui montre qu'une expérience est exigée (« 5+ years », « Senior »), sinon None."""
    text = f"{opp.titre}\n{opp.extrait}"
    if RE_JUNIOR.search(opp.titre):
        return None
    m = RE_EXPERIENCE.search(text)
    return " ".join(m.group(0).split())[:40] if m else None


@dataclass
class ScoreResult:
    score: int
    reason: str
    flags: list[str] = field(default_factory=list)

    @property
    def scam(self) -> bool:
        return any(f.startswith(SCAM) for f in self.flags)

    @property
    def expired(self) -> bool:
        return any(f.startswith(EXPIRED) for f in self.flags)


def settings_with_defaults(cfg: dict[str, Any] | None) -> dict[str, Any]:
    merged = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    for key, value in (cfg or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged


# --- Critères ----------------------------------------------------------------------

def eligibility_verdict(opp: Opportunity) -> tuple[str, str]:
    """« admis », « inconnu » ou « exclu », avec ce qui a décidé."""
    elig = opp.eligibilite
    if elig.exclus:
        return "exclu", ", ".join(elig.exclus)
    if elig.regions:
        return "admis", ", ".join(elig.regions)
    if elig.a_distance:
        return "admis", "à distance"
    return "inconnu", "éligibilité inconnue"


def domain_level(opp: Opportunity) -> tuple[str, str]:
    main = [d for d in opp.domaines if d in MAIN_DOMAINS]
    if main:
        return "principal", ", ".join(main)
    if "informatique" in opp.domaines:
        return "informatique", "informatique"
    return "autre", "hors domaine"


def urgency_level(opp: Opportunity, today: date, days: dict[str, int]) -> tuple[str, str]:
    if opp.vitesse == "B":
        return "semaine", "vitesse B"
    if opp.date_limite and opp.date_limite >= today:
        left = (opp.date_limite - today).days
        if left <= days["semaine"]:
            return "semaine", f"limite dans {left} j"
        if left <= days["mois"]:
            return "mois", f"limite dans {left} j"
    return "autre", "pas d'urgence connue"


# --- Drapeaux --------------------------------------------------------------------------

def lookalike_of(url: str, known_domains: Iterable[str], similarity: int) -> str | None:
    """Domaine connu que celui de l'URL imite (« micros0ft.com » pour « microsoft.com »)."""
    domain = registered_domain(url) if url else ""
    known = set(known_domains)
    if not domain or domain in known:
        return None
    for official in known:
        if fuzz.ratio(domain, official) >= similarity:
            return official
    return None


def scam_and_expiry_flags(opp: Opportunity, today: date, known_domains: Iterable[str],
                          similarity: int, stale_after_days: int = 0) -> list[str]:
    text = f"{opp.titre}\n{opp.extrait}"
    flags: list[str] = []
    if opp.type in FEE_SENSITIVE_TYPES and RE_FEES.search(text):
        flags.append(f"{SCAM} : frais demandés pour une candidature")
    host = (urlsplit(opp.url).hostname or "").lower() if opp.url else ""
    if host in MESSAGING_HOSTS or (RE_MESSAGING_ONLY.search(text) and not opp.url):
        flags.append(f"{SCAM} : contact uniquement par messagerie ou téléphone")
    if m := RE_GUARANTEED.search(text):
        flags.append(f"{SCAM} : promesse garantie (« {m.group(0)} »)")
    if official := lookalike_of(opp.url, known_domains, similarity):
        flags.append(f"{SCAM} : domaine {registered_domain(opp.url)} qui imite {official}")
    if opp.date_limite and opp.date_limite < today:
        flags.append(f"{EXPIRED} : date limite passée ({opp.date_limite.isoformat()})")
    else:
        years = [int(y) for y in RE_YEAR.findall(opp.titre)]
        if years and max(years) < today.year:
            flags.append(f"{EXPIRED} : édition {max(years)} republiée")
        elif not opp.date_limite and (started := academic_year_started(opp.titre, today)):
            flags.append(f"{EXPIRED} : année universitaire {started} déjà commencée, "
                         "sans date limite")
        elif (stale_after_days and not opp.date_limite
              and (published := published_date(opp.extrait))
              and (age := (today - published).days) > stale_after_days):
            flags.append(f"{EXPIRED} : annonce publiée le {published.isoformat()} "
                         f"(il y a {age} jours), sans date limite")
    return flags


# --- Score ------------------------------------------------------------------------------

def compute(opp: Opportunity, today: date, known_domains: Iterable[str] = (),
            cfg: dict[str, Any] | None = None) -> ScoreResult:
    c = settings_with_defaults(cfg)
    elig, elig_why = eligibility_verdict(opp)
    dom, dom_why = domain_level(opp)
    urg, urg_why = urgency_level(opp, today, c["urgency_days"])
    parts = [
        (c["eligibility"][elig], "éligibilité", elig_why),
        (c["domain"][dom], "domaine", dom_why),
        (c["cost"][opp.cout], "coût", opp.cout),
        (c["urgency"][urg], "urgence", urg_why),
    ]
    bonus = int((c["type_bonus"] or {}).get(opp.type, 0))
    if bonus:
        parts.append((bonus, "profil", opp.type))
    if c["experience_penalty"] and (why := experience_required(opp)):
        parts.append((-abs(int(c["experience_penalty"])), "expérience exigée", why))
    total = max(0, min(100, sum(points for points, _, _ in parts)))
    reason = " · ".join(f"{label} {points:+d} ({why})" if label in ("profil", "expérience exigée")
                        else f"{label} {points} ({why})" for points, label, why in parts)
    flags = scam_and_expiry_flags(opp, today, known_domains, c["lookalike_similarity"],
                                  int(c["stale_after_days"] or 0))
    if why := advice_article(opp.titre, c["article_titles"]):
        flags.append(f"{ARTICLE} : guide ou conseils, pas une offre (« {why} »)")
    return ScoreResult(total, reason, flags)


def apply_score(opp: Opportunity, today: date, known_domains: Iterable[str] = (),
                cfg: dict[str, Any] | None = None) -> Opportunity:
    """Fiche avec score, raison et drapeaux ; une fiche périmée passe en « expiré »."""
    result = compute(opp, today, known_domains, cfg)
    update: dict[str, Any] = {"score": result.score, "raison": result.reason,
                              "drapeaux": result.flags}
    if result.expired and opp.statut == "nouveau":
        update["statut"] = "expiré"
    return opp.model_copy(update=update)


def alert_level(opp: Opportunity, cfg: dict[str, Any] | None = None) -> str:
    """Canal d'une fiche notée : « immediat », « resume », « archive » ou « exclu »."""
    c = settings_with_defaults(cfg)
    if any(f.startswith((SCAM, EXPIRED, ARTICLE)) for f in opp.drapeaux) or opp.statut == "expiré":
        return "exclu"
    if opp.score >= c["immediate_threshold"]:
        return "immediat"
    if opp.score >= c["digest_threshold"]:
        return "resume"
    return "archive"
