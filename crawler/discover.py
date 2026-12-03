"""F12 — Découverte de sources candidates.

Quand le crawler lit l'annonce complète d'un site relais (crawler/article.py), il y trouve
presque toujours le lien officiel (« Apply here », « Official website »). Si ce site n'est
pas encore dans le registre, c'est une source candidate : l'organisation publie des
opportunités, et la surveiller directement donne l'information avant les relais.

Un lien vers une plateforme de recrutement connue (Greenhouse, Lever, Ashby, Recruitee,
Workable) devient directement une proposition `api`, la plus fiable ; sinon une
proposition `html` sur la page citée.

Rien n'est ajouté tout seul : chaque candidat est proposé avec une ligne prête à coller
dans `config/sources.csv` (résumé quotidien et onglet Sources du tableau de bord). C'est
l'utilisateur qui valide, en ajoutant la ligne.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from crawler.urls import registered_domain

# Sites jamais proposés : réseaux sociaux, raccourcisseurs, outils, hébergeurs de fichiers.
DEFAULT_IGNORE = [
    "facebook.com", "twitter.com", "x.com", "linkedin.com", "instagram.com", "youtube.com",
    "youtu.be", "tiktok.com", "t.me", "telegram.me", "whatsapp.com", "wa.me", "pinterest.com",
    "reddit.com", "bit.ly", "tinyurl.com", "ow.ly", "buff.ly", "lnkd.in", "google.com",
    "goo.gl", "forms.gle", "wordpress.com", "wp.com", "gravatar.com", "feedburner.com",
    "apple.com", "microsoft.com", "mailchimp.com", "eepurl.com", "dropbox.com", "wikipedia.org",
    "amazon.com", "paypal.com", "addtoany.com", "sharethis.com", "disqus.com",
]
DEFAULTS: dict[str, Any] = {"enabled": True, "ignore_domains": [], "digest_max": 5}

# Plateformes de recrutement : lien public → URL de l'API publique déjà gérée par le crawler.
ATS_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^(?:job-)?boards\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)", re.I),
     "https://boards-api.greenhouse.io/v1/boards/{}/jobs"),
    (re.compile(r"^jobs\.lever\.co/([\w-]+)", re.I),
     "https://api.lever.co/v0/postings/{}?mode=json"),
    (re.compile(r"^jobs\.ashbyhq\.com/([\w.-]+)", re.I),
     "https://api.ashbyhq.com/posting-api/job-board/{}"),
    (re.compile(r"^apply\.workable\.com/([\w-]+)", re.I),
     "https://apply.workable.com/api/v1/widget/accounts/{}"),
    (re.compile(r"^([\w-]+)\.recruitee\.com", re.I), "https://{}.recruitee.com/api/offers/"),
]


@dataclass(frozen=True)
class Candidate:
    domaine: str  # domaine principal, ou « greenhouse:<board> » pour un ATS
    url: str  # lien vu dans l'annonce
    methode: str  # « api » (ATS reconnu) ou « html »
    url_source: str  # URL à surveiller

    def csv_line(self, title: str) -> str:
        """Ligne prête pour config/sources.csv (famille et types à préciser)."""
        sid = re.sub(r"[^a-z0-9]+", "-", self.domaine.lower()).strip("-")[:40]
        # Un compte ATS a son propre nom ; une page web prend le titre de l'annonce.
        label = self.domaine.split(":", 1)[1].title() if self.methode == "api" else title
        org = re.sub(r"[,\"\n]", " ", label)[:60].strip() or self.domaine
        vitesse, freq = ("B", 60) if self.methode == "api" else ("A", 1440)
        return (f"{sid},{org},À classer,Toutes,{self.url_source},{self.methode},{vitesse},"
                f"{freq},v1,oui,Monde,en,,,Proposée par la découverte (F12)")


def discovery_settings(settings: dict[str, Any] | None) -> dict[str, Any]:
    return {**DEFAULTS, **((settings or {}).get("discovery") or {})}


def ats_candidate(url: str) -> Candidate | None:
    parts = urlsplit(url)
    where = f"{parts.netloc.lower()}{parts.path}" + (f"?{parts.query}" if parts.query else "")
    for pattern, api in ATS_PATTERNS:
        if m := pattern.match(where):
            name = m.group(1)
            platform = api.split("//")[1].split("/")[0].split(".")[-2]
            if name.lower() in {"api", "www", "jobs", "embed"}:
                return None
            return Candidate(f"{platform}:{name.lower()}", url, "api", api.format(name))
    return None


def clean_link(url: str) -> str:
    """Lien sans suivi (utm_…, fragment) : la même page n'est proposée qu'une fois."""
    parts = urlsplit(url)
    query = "&".join(q for q in parts.query.split("&") if q and not q.startswith("utm_"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def find_candidates(links: Iterable[str], page_url: str, known_domains: set[str],
                    ignore: Iterable[str] = ()) -> list[Candidate]:
    """Sites cités par une annonce qui ne sont ni le relais lui-même, ni déjà suivis.

    `known_domains` : domaines du registre et comptes ATS déjà suivis (« lever:andela »).
    """
    relay = registered_domain(page_url)
    skip = set(DEFAULT_IGNORE) | set(ignore) | {relay}
    found: dict[str, Candidate] = {}
    for link in links:
        if not link.startswith(("https://", "http://")):
            continue
        link = clean_link(link)
        if ats := ats_candidate(link):
            if ats.domaine not in known_domains:
                found.setdefault(ats.domaine, ats)
            continue
        domain = registered_domain(link)
        if not domain or "." not in domain or domain in skip or domain in known_domains:
            continue
        found.setdefault(domain, Candidate(domain, link, "html", link))
    return list(found.values())


def known_ats(source_urls: Iterable[str]) -> set[str]:
    """Identifiants « plateforme:compte » des sources ATS déjà au registre."""
    out = set()
    for url in source_urls:
        parts = urlsplit(url)
        host, path = parts.netloc.lower(), parts.path.strip("/").split("/")
        if host == "boards-api.greenhouse.io" and len(path) >= 3:
            out.add(f"greenhouse:{path[2].lower()}")
        elif host == "api.lever.co" and len(path) >= 3:
            out.add(f"lever:{path[2].lower()}")
        elif host == "api.ashbyhq.com" and path:
            out.add(f"ashbyhq:{path[-1].lower()}")
        elif host == "apply.workable.com" and path:
            out.add(f"workable:{path[-1].lower()}")
        elif host.endswith(".recruitee.com"):
            out.add(f"recruitee:{host.split('.')[0]}")
    return out
