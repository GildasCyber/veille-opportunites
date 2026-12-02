"""F6 — Extraction par règles : un changement détecté devient une fiche structurée.

Deux formes d'entrée :
- un élément d'une liste (offre d'une API, entrée d'un flux RSS) : il a son propre lien ;
- un changement sur une page (lignes ajoutées) : la fiche pointe vers la page.

Les règles lisent le texte (titre + détails + extrait) et cherchent les dates, le coût,
l'éligibilité et la langue, en français et en anglais. Ce qu'elles ne trouvent pas reste
vide (« inconnu ») : le score (F9) en tient compte. L'IA (PR D) ne viendra que compléter
ces règles, jamais les remplacer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from email.utils import parsedate_to_datetime

from crawler.collectors.base import Item
from crawler.detect import MONTHS_EN, MONTHS_FR, Change
from crawler.models import Cost, Eligibility, Opportunity, Source
from crawler.urls import opportunity_id, registered_domain

EXCERPT_MAX = 3000  # texte gardé dans la fiche (tableau de bord) ; Telegram en montre moins


@dataclass
class Candidate:
    """Ce qu'un changement apporte avant extraction."""

    source: Source
    title: str
    url: str
    text: str  # tout le texte utile (titre, détails, lignes ajoutées)
    page_level: bool = False  # True : pas de lien propre, la fiche pointe vers la page


def candidates_from_items(source: Source, items: list[Item]) -> list[Candidate]:
    return [Candidate(source, it.title.strip() or source.organisation, it.url or source.url,
                      "\n".join(p for p in (it.title, it.extra) if p))
            for it in items]


def candidate_from_page(source: Source, change: Change) -> Candidate:
    """Changement sur une page : le titre est la première ligne ajoutée assez parlante."""
    lines = change.added or change.opened
    title = next((line for line in lines if len(line) >= 12), lines[0] if lines else "")
    return Candidate(source, title[:200] or source.organisation, source.url,
                     "\n".join(change.added), page_level=True)


# --- Dates ---------------------------------------------------------------------

_MONTHS = {m: i + 1 for i, m in enumerate(MONTHS_EN)} | {m: i + 1 for i, m in enumerate(MONTHS_FR)}
_MONTHS |= {m[:3]: i + 1 for i, m in enumerate(MONTHS_EN)}
_MONTHS |= {"sept": 9, "fevrier": 2, "aout": 8, "decembre": 12, "janv": 1, "févr": 2,
            "avr": 4, "juil": 7, "déc": 12, "oct": 10, "nov": 11}
_MONTH_RE = "|".join(sorted((re.escape(m) for m in _MONTHS), key=len, reverse=True))

RE_DATES = [
    # 2027-01-15
    ("iso", re.compile(r"\b(?P<y>20\d\d)-(?P<m>\d{1,2})-(?P<d>\d{1,2})\b")),
    # 15/01/2027 ou 15.01.2027 (ordre français jour/mois)
    ("dmy", re.compile(r"\b(?P<d>\d{1,2})[/.](?P<m>\d{1,2})[/.](?P<y>20\d\d)\b")),
    # 15 janvier 2027, 1er mars 2027, 15 Jan. 2027
    ("d_month_y", re.compile(
        rf"\b(?P<d>\d{{1,2}})(?:er|st|nd|rd|th)?\s+(?P<mon>{_MONTH_RE})\.?,?\s+(?P<y>20\d\d)\b",
        re.IGNORECASE)),
    # January 15, 2027 / Jan 15 2027
    ("month_d_y", re.compile(
        rf"\b(?P<mon>{_MONTH_RE})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>20\d\d)\b",
        re.IGNORECASE)),
]

# Mots qui annoncent le rôle d'une date, cherchés juste avant elle.
DATE_ROLES = {
    "date_limite": re.compile(
        r"deadline|date limite|apply by|apply before|applications? close|clos(?:e|es|ing)|"
        r"clôture|avant le|au plus tard|jusqu'au|until|due|expire|fin des candidatures|"
        r"submit by|register by|inscriptions? jusqu",
        re.IGNORECASE),
    "ouverture": re.compile(
        r"open(?:s|ing)?(?: on| from)?|ouverture|ouvert(?:es)? (?:le|à partir)|à partir du|"
        r"launch(?:es)? on|starting from|applications? open",
        re.IGNORECASE),
    "debut": re.compile(
        r"start(?:s|ing)? (?:date|on)|program(?:me)? starts|begins?|début|démarr|commence|"
        r"rentrée|cohort starts|kick-?off|event date|du\s*$",
        re.IGNORECASE),
}
ROLE_WINDOW = 60  # nombre de caractères regardés avant la date


def _to_date(kind: str, m: re.Match[str]) -> date | None:
    try:
        year, day = int(m["y"]), int(m["d"])
        month = _MONTHS[m["mon"].lower()] if "mon" in m.groupdict() else int(m["m"])
        if kind == "dmy" and month > 12 >= day:  # 01/15/2027 écrit à l'américaine
            day, month = month, day
        return date(year, month, day)
    except (ValueError, KeyError):
        return None


def find_dates(text: str) -> list[tuple[int, date]]:
    """Toutes les dates du texte, avec leur position, sans doublon de position."""
    found: dict[int, date] = {}
    taken: list[range] = []
    for kind, regex in RE_DATES:
        for m in regex.finditer(text):
            if any(m.start() in r for r in taken):
                continue
            d = _to_date(kind, m)
            if d:
                found[m.start()] = d
                taken.append(range(m.start(), m.end()))
    return sorted(found.items())


def extract_dates(text: str) -> dict[str, date]:
    """Attribue chaque date au rôle annoncé juste avant elle (le plus proche gagne)."""
    roles: dict[str, date] = {}
    for pos, d in find_dates(text):
        window = text[max(0, pos - ROLE_WINDOW):pos]
        best, best_end = None, -1
        for role, regex in DATE_ROLES.items():
            for m in regex.finditer(window):
                if m.end() > best_end:
                    best, best_end = role, m.end()
        if best and best not in roles:
            roles[best] = d
    return roles


# --- Coût ------------------------------------------------------------------------

RE_COST = [
    ("payant", re.compile(
        r"(?:fees?|frais|costs?|coût|prix|price|tarif|tuition)[^.\n]{0,30}?"
        r"(?:[$€£]\s?\d|\d[\d\s.,]*\s?(?:€|eur\b|usd\b|\$|fcfa|xof))|"
        r"\bpayant|paid (?:program|course|bootcamp)",
        re.IGNORECASE)),
    ("gratuit", re.compile(
        r"fully[- ]funded|full scholarship|entièrement financée?s?|bourse complète|"
        r"free of charge|\bfree\b|gratuite?s?|no (?:application )?fees?|sans frais|"
        r"tuition[- ]free|all expenses? (?:paid|covered)|tous frais payés|prise en charge totale",
        re.IGNORECASE)),
    ("partiel", re.compile(
        r"partial(?:ly)?[- ](?:funded|scholarship)|partiellement financée?|tuition waiver|"
        r"réduction des frais|bourse partielle|stipend only|fee waiver",
        re.IGNORECASE)),
]


def extract_cost(text: str) -> Cost:
    """Le plus favorable trouvé l'emporte, sauf un prix explicite sans mention de gratuité."""
    hits = {label for label, regex in RE_COST if regex.search(text)}
    if "gratuit" in hits:
        return "gratuit"
    if "partiel" in hits:
        return "partiel"
    if "payant" in hits:
        return "payant"
    return "inconnu"


# --- Éligibilité ---------------------------------------------------------------------

REGIONS = {
    "Burkina Faso": r"burkina|burkinab[eè]",
    "Afrique de l'Ouest": r"west africa|afrique de l'ouest|ecowas|cedeao|uemoa|waemu",
    # « South Africa(n) » désigne un seul pays, pas le continent : exclu de « Afrique ».
    "Afrique": r"(?<!south )(?<!south-)\b(?:africa\b|african)|(?<!du )\bafrique\b|"
               r"(?<!sud-)africain|sub-saharan|subsaharienne",
    "EMEA": r"\bemea\b",
    "Pays en développement": r"developing countr|pays en (?:voie de )?développement|"
                             r"low[- ]and middle[- ]income|\blmics?\b|global south",
    "Monde": r"worldwide|all countries|all nationalities|any country|anywhere in the world|"
             r"open to (?:applicants|candidates|students) from all|international (?:applicants|"
             r"students)|tous les pays|toutes nationalités|monde entier|global(?:ly)? open",
}
RE_REGIONS = {name: re.compile(p, re.IGNORECASE) for name, p in REGIONS.items()}

EXCLUSIONS = {
    "États-Unis uniquement": r"\b(?:us|usa|u\.s\.)[- ]only\b|authori[sz]ed to work in the "
                             r"(?:us|u\.s\.|united states)|u\.s\. citizens? only|"
                             r"must be a (?:us|u\.s\.) (?:citizen|resident)|"
                             r"us citizenship required",
    "Union européenne uniquement": r"\beu (?:citizens|nationals|residents) only|"
                                   r"citoyens? (?:de l')?(?:ue|union européenne) uniquement|"
                                   r"right to work in the eu",
    "Royaume-Uni uniquement": r"\buk[- ]only\b|right to work in the uk|uk residents only",
    "Nationaux uniquement": r"citizens of \w+ only|réservée? aux (?:ressortissants|nationaux)",
    "Habilitation de sécurité": r"security clearance|clearance required|habilitation (?:secret|"
                                r"défense)",
}
RE_EXCLUSIONS = {name: re.compile(p, re.IGNORECASE) for name, p in EXCLUSIONS.items()}

# Offres réservées aux ressortissants d'un pays (« for young South African graduates »,
# « Nigerian startups », « réservé aux Sénégalais »). Burkinabè n'y est pas : c'est nous.
NATIONALITIES = {
    "Afrique du Sud": r"south[- ]africans?|sud-africains?",
    "Nigeria": r"nigerians?|nigérians?", "Kenya": r"kenyans?", "Ghana": r"ghanaians?|ghanéens?",
    "Rwanda": r"rwandans?|rwandais", "Ouganda": r"ugandans?", "Tanzanie": r"tanzanians?",
    "Zambie": r"zambians?", "Zimbabwe": r"zimbabweans?", "Éthiopie": r"ethiopians?",
    "Égypte": r"egyptians?|égyptiens?", "Maroc": r"moroccans?|marocains?",
    "Tunisie": r"tunisians?|tunisiens?", "Algérie": r"algerians?|algériens?",
    "Cameroun": r"cameroonians?|camerounais", "Côte d'Ivoire": r"ivorians?|ivoiriens?",
    "Sénégal": r"senegalese|sénégalais", "Mali": r"malians?|maliens?",
    "Malawi": r"malawians?", "Namibie": r"namibians?", "Inde": r"indians?",
    "Pakistan": r"pakistanis?", "États-Unis": r"americans?", "Canada": r"canadians?",
    "Royaume-Uni": r"british", "Australie": r"australians?",
}
_PEOPLE = (r"(?:(?:young|early[- ]career|female|women|youth|black)\s+)?(?:citizens?|nationals?|"
           r"graduates?|students?|youths?|residents?|applicants?|women|girls|startups?|"
           r"entrepreneurs?|innovators?|researchers?|developers?|professionals?|"
           r"jeunes|diplômés|étudiants|ressortissants|citoyens)")
_FOR = r"(?:for|to|only|exclusively|réservée?s? aux|ouverte?s? aux|destinée?s? aux)"
# Forme explicite : « for young Nigerians », « for South African graduates », « réservé aux
# Sénégalais ». Elle l'emporte sur une région large venue d'un nom (« Airtel Africa »).
RE_NAT_EXPLICIT = {
    country: re.compile(rf"\b{_FOR}\s+(?:young\s+|jeunes\s+)?(?:{nat})\b"
                        rf"(?=\s+{_PEOPLE}\b|\s*(?:$|[.,;:!)(]|(?:and|or|et|ou)\b))",
                        re.IGNORECASE)
    for country, nat in NATIONALITIES.items()
}
# Forme simple : « Nigerian students ». Ignorée si une région large est aussi citée.
RE_NAT_PEOPLE = {
    country: re.compile(rf"\b(?:{nat})\s+{_PEOPLE}\b", re.IGNORECASE)
    for country, nat in NATIONALITIES.items()
}
NATIONALS_ONLY = "Réservé aux ressortissants"
# Une région large trouvée en plus (« Africans, including Nigerian students ») : la forme
# simple n'est pas une restriction.
OPEN_REGIONS = {"Burkina Faso", "Afrique de l'Ouest", "Afrique", "Pays en développement",
                "Monde"}


def nationality_restrictions(text: str, regions: list[str]) -> list[str]:
    """Pays dont seuls les ressortissants peuvent postuler, d'après le texte.

    Le Burkina cité aussi (« Nigerians and Burkinabè ») : aucune restriction pour nous.
    """
    if "Burkina Faso" in regions:
        return []
    explicit = [c for c, regex in RE_NAT_EXPLICIT.items() if regex.search(text)]
    if explicit:
        return explicit
    if OPEN_REGIONS.intersection(regions):
        return []
    return [c for c, regex in RE_NAT_PEOPLE.items() if regex.search(text)]


RE_REMOTE = re.compile(r"\bremote\b|à distance|télétravail|work from (?:home|anywhere)|"
                       r"(?:fully|100\s?%) online|online (?:program|course|bootcamp|event)|"
                       r"(?:formation|cours|programme) en ligne|virtual", re.IGNORECASE)
RE_ONSITE = re.compile(r"on[- ]?site|in[- ]office|sur site|en présentiel|relocat", re.IGNORECASE)
RE_AGE = re.compile(
    r"(?:under|below|younger than|moins de|not older than|maximum(?: age)?(?: of)?|âge maximum"
    r"(?: de)?|at most)\s*:?\s*(\d{2})\s*(?:years|ans)?|"
    r"(?:aged?|âgée?s? de)\s*\d{2}\s*(?:-|–|to|à)\s*(\d{2})",
    re.IGNORECASE)
DEGREES = [
    ("Doctorat", r"\bph\.?d\b|doctorat|doctoral"),
    ("Master", r"\bmaster'?s?\b|\bmsc\b|bac\s?\+\s?5"),
    ("Licence", r"bachelor'?s?|\blicence\b|\bbsc\b|bac\s?\+\s?3|undergraduate degree"),
]


def extract_eligibility(text: str) -> Eligibility:
    regions = [name for name, regex in RE_REGIONS.items() if regex.search(text)]
    excluded = [name for name, regex in RE_EXCLUSIONS.items() if regex.search(text)]
    if countries := nationality_restrictions(text, regions):
        excluded.append(f"{NATIONALS_ONLY} : {', '.join(countries)}")
        regions = []  # « Afrique » venait d'un nom (« Airtel Africa »), pas des conditions
    remote: bool | None = None
    if RE_REMOTE.search(text):
        remote = True
    elif RE_ONSITE.search(text):
        remote = False
    age = None
    if m := RE_AGE.search(text):
        age = int(m.group(1) or m.group(2))
    return Eligibility(regions=regions, exclus=excluded, a_distance=remote, age_max=age,
                       diplome=required_degree(text))


RE_REQUIRED = re.compile(r"requis|required|requires?|exigée?|titulaires? d'une?|holders? of|"
                         r"diplôme de|degree in|must (?:have|hold)|minimum|au moins",
                         re.IGNORECASE)
REQUIRED_WINDOW = 40


def required_degree(text: str) -> str | None:
    """Diplôme exigé : un diplôme cité à côté d'un mot d'exigence (« licence requise »).

    « Bourse de master » décrit le programme, pas le diplôme demandé : il est ignoré.
    """
    for name, pattern in DEGREES:
        for m in re.finditer(pattern, text, re.IGNORECASE):
            around = text[max(0, m.start() - REQUIRED_WINDOW):m.end() + REQUIRED_WINDOW]
            if RE_REQUIRED.search(around):
                return name
    return None


def refresh_eligibility(opp: Opportunity) -> Opportunity:
    """Fiche enregistrée avant une amélioration des règles : on ajoute les restrictions
    que les règles actuelles trouvent. Une offre réservée à une nationalité perd les
    régions larges (« Afrique ») qu'on lui avait données à tort."""
    rules = extract_eligibility(f"{opp.titre}\n{opp.extrait}")
    new = [x for x in rules.exclus if x not in opp.eligibilite.exclus]
    if not new:
        return opp
    regions = opp.eligibilite.regions
    if any(x.startswith(NATIONALS_ONLY) for x in new):
        regions = [r for r in regions if r in rules.regions]
    elig = opp.eligibilite.model_copy(update={"exclus": opp.eligibilite.exclus + new,
                                              "regions": regions})
    return opp.model_copy(update={"eligibilite": elig})


# --- Date de publication -----------------------------------------------------------------

RE_ISO_LINE = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})(?:[T ][\d:.+Z-]*)?\s*$")


def published_date(text: str) -> date | None:
    """Date de publication d'un élément de flux : une ligne qui n'est qu'une date
    (« Fri, 04 Sep 2026 16:38:59 +0000 » d'un flux RSS, « 2026-09-04 » d'une API)."""
    for line in text.splitlines():
        line = line.strip()
        if not line or len(line) > 40:
            continue
        if m := RE_ISO_LINE.match(line):
            try:
                return date.fromisoformat(m.group(1))
            except ValueError:
                continue
        if re.match(r"^(?:[A-Z][a-z]{2}, )?\d{1,2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}", line):
            try:
                return parsedate_to_datetime(line).date()
            except (TypeError, ValueError):
                continue
    return None


# --- Langue ----------------------------------------------------------------------------

FR_WORDS = {"le", "la", "les", "des", "et", "pour", "une", "du", "est", "dans", "avec",
            "sur", "candidature", "bourse", "date", "limite", "au", "aux"}
EN_WORDS = {"the", "and", "for", "with", "to", "of", "is", "are", "apply", "you", "your",
            "on", "in", "deadline", "program", "scholarship"}


def detect_language(text: str, default: str = "") -> str:
    words = re.findall(r"[a-zàâçéèêëîïôûùüÿœ']+", text.lower())
    fr = sum(w in FR_WORDS for w in words)
    en = sum(w in EN_WORDS for w in words)
    if fr == en == 0:
        return default or "autre"
    return "fr" if fr > en else "en"


# --- Fiche ---------------------------------------------------------------------------------

def organisation_of(src: Source, url: str) -> str:
    """Une recherche par mots-clés n'est pas une organisation : on garde le site trouvé."""
    if src.methode == "motcle":
        return registered_domain(url) or src.organisation
    return src.organisation


def extract(candidate: Candidate, now: datetime) -> Opportunity:
    """Fiche brute : sans étiquettes (F7), sans fusion (F8) ni score (F9)."""
    src = candidate.source
    text = candidate.text
    dates = extract_dates(text)
    url = candidate.url or src.url
    seen = now.isoformat(timespec="seconds")
    excerpt = text if len(text) <= EXCERPT_MAX else text[: EXCERPT_MAX - 1] + "…"
    return Opportunity(
        id=opportunity_id(url, candidate.title if candidate.page_level else ""),
        titre=" ".join(candidate.title.split())[:300],
        organisation=organisation_of(src, url),
        famille=src.famille,
        vitesse=src.vitesse,
        eligibilite=extract_eligibility(text),
        cout=extract_cost(text),
        langue=detect_language(text, src.langue),
        ouverture=dates.get("ouverture"),
        date_limite=dates.get("date_limite"),
        debut=dates.get("debut"),
        url=url,
        source_id=src.id,
        premiere_detection=seen,
        premiere_source=src.id,
        extrait=excerpt,
        vu_le=seen,
    )
