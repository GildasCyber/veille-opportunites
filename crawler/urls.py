"""Normalisation des URL et identifiant de fiche (section 4 : « empreinte de l'URL normalisée »).

Deux liens qui mènent à la même page doivent donner le même identifiant : on retire ce qui
varie sans changer la page (www, paramètres de suivi utm_*, ancre, barre finale…).
"""

from __future__ import annotations

import hashlib
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Paramètres de suivi ajoutés par les newsletters, réseaux sociaux et sites relais.
TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src", "source", "src",
                   "igshid", "si", "trk", "_hsenc", "_hsmi"}


def normalize_url(url: str) -> str:
    """https://WWW.Ex.org/a/?utm_source=x&b=2#top -> https://ex.org/a?b=2"""
    url = url.strip()
    if not url:
        return ""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    host = host.removeprefix("www.")
    if parts.port and parts.port not in (80, 443):
        host = f"{host}:{parts.port}"
    path = parts.path.rstrip("/") or ""
    query = sorted(
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    )
    return urlunsplit(("https", host, path, urlencode(query), ""))


def registered_domain(url: str) -> str:
    """Domaine principal approximatif : jobs.ex.co.uk -> ex.co.uk, careers.ex.org -> ex.org."""
    host = (urlsplit(url.strip()).hostname or "").lower().removeprefix("www.")
    labels = host.split(".")
    # Suffixes à deux niveaux les plus courants (co.uk, gov.bf, ac.za…).
    if len(labels) >= 3 and labels[-2] in {"co", "com", "gov", "ac", "org", "edu", "gouv",
                                          "net"}:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def opportunity_id(url: str, title: str = "") -> str:
    """Empreinte de l'URL normalisée.

    Quand l'opportunité n'a pas d'URL propre (changement sur une page sans liens), le
    titre est ajouté : deux annonces différentes sur la même page restent deux fiches.
    """
    key = normalize_url(url)
    if title:
        key += "\n" + " ".join(title.lower().split())
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
