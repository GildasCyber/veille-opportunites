"""Tableau de bord (section 6) : une page statique publiée sur GitHub Pages.

La page est un seul fichier HTML. Les fiches y sont rangées en JSON ; quelques lignes de
JavaScript les filtrent et les trient dans le navigateur, sans serveur.

Le dépôt est public, donc la page aussi : on n'y met que des offres publiques. Les suites
données par l'utilisateur (/postule, /ignore, /prepare) restent privées : la page montre
seulement si une fiche est ouverte, expirée ou écartée.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from crawler.classify import Rules, classify_domains, domain_text
from crawler.extract import NATIONALS_ONLY, refresh_eligibility
from crawler.models import Opportunity
from crawler.notify.digest import registry_keys
from crawler.score import ARTICLE, EXPIRED, SCAM, apply_score
from crawler.storage import Storage
from crawler.urls import registered_domain

TEMPLATES = Path(__file__).parent / "templates"
CANDIDATES_SHOWN = 30  # sources candidates (F12) dans l'onglet Sources
EXCERPT_MAX = 3000  # texte complet dans « Détails » : moins besoin d'ouvrir le lien
RE_SCORE_PART = re.compile(r"^(.+?) ([+-]?\d+) \((.*)\)$")

# Ordre d'affichage des types : la montée en compétences d'abord.
# Familles qui relaient des offres publiées ailleurs : « repérée sur », pas « proposée par ».
RELAY_FAMILIES = {"Sites relais", "Médias tech africains", "Recherche par mots-clés"}
KEYWORD_PREFIX = "Recherche « "

SKILL_TYPES = ["Formation / bootcamp", "Certification", "Bourse d'études",
               "Fellowship / mentorat", "Compétition", "Stage"]


def state_of(opp: Opportunity, today: date) -> str:
    """« ouverte », « expirée », « article » (conseils, pas une offre), « non éligible »
    (réservée à une autre nationalité) ou « écartée » (arnaque), sans révéler les retours
    privés."""
    if any(f.startswith(SCAM) for f in opp.drapeaux):
        return "écartée"
    expired = (opp.statut == "expiré" or any(f.startswith(EXPIRED) for f in opp.drapeaux)
               or (opp.date_limite is not None and opp.date_limite < today))
    if expired:
        return "expirée"
    if any(f.startswith(ARTICLE) for f in opp.drapeaux):
        return "article"
    if any(x.startswith((NATIONALS_ONLY, "Nationaux uniquement")) for x in opp.eligibilite.exclus):
        return "non éligible"
    return "ouverte"


def eligibility_text(opp: Opportunity) -> str:
    e = opp.eligibilite
    parts = []
    if e.regions:
        parts.append(", ".join(e.regions))
    if e.a_distance:
        parts.append("à distance")
    if e.exclus:
        parts.append("exclus : " + ", ".join(e.exclus))
    if e.diplome:
        parts.append(f"diplôme : {e.diplome}")
    if e.age_max:
        parts.append(f"{e.age_max} ans max")
    return " · ".join(parts) or "inconnue"


def safe_url(url: str) -> str:
    return url if url.startswith(("https://", "http://")) else ""


def score_parts(reason: str) -> list[dict[str, Any]]:
    """« éligibilité 40 (Afrique) · domaine 25 (cyber) » → lignes du détail du score."""
    parts = []
    for chunk in reason.split(" · "):
        if m := RE_SCORE_PART.match(chunk.strip()):
            parts.append({"critere": m.group(1), "points": int(m.group(2)), "pourquoi": m.group(3)})
    return parts


def clean_text(text: str, limit: int = EXCERPT_MAX) -> str:
    """Espaces normalisés, paragraphes gardés, longueur limitée."""
    lines = [" ".join(line.split()) for line in text.splitlines()]
    out = "\n".join(line for line in lines if line)
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0] + "…"
    return out


def opportunity_row(opp: Opportunity, today: date,
                    sources: dict[str, dict[str, Any]] | None = None) -> dict:
    src = (sources or {}).get(opp.source_id, {})
    e = opp.eligibilite
    site = registered_domain(opp.url) if opp.url else ""
    organisation = opp.organisation
    if organisation.startswith(KEYWORD_PREFIX):  # fiches d'avant la correction
        organisation = site
    keyword = opp.source_id.startswith("kw-")
    return {
        "id": opp.short_id,
        "titre": opp.titre,
        "organisation": organisation,
        "site": site,
        "relais": keyword or opp.famille in RELAY_FAMILIES,
        "type": opp.type or "Non classé",
        "famille": opp.famille,
        "vitesse": opp.vitesse,
        "domaines": opp.domaines,
        "eligibilite": eligibility_text(opp),
        "cout": opp.cout,
        "ouverture": opp.ouverture.isoformat() if opp.ouverture else "",
        "date_limite": opp.date_limite.isoformat() if opp.date_limite else "",
        "debut": opp.debut.isoformat() if opp.debut else "",
        "url": safe_url(opp.url),
        "source": src.get("organisation")
        or ("recherche par mots-clés" if keyword else opp.source_id),
        "source_url": safe_url(src.get("url", "")),
        "langue": opp.langue,
        "elig": {"regions": e.regions, "exclus": e.exclus, "a_distance": e.a_distance,
                 "age_max": e.age_max, "diplome": e.diplome},
        "detection": opp.premiere_detection[:10],
        "vu_le": opp.vu_le[:10],
        "score": opp.score,
        "raison": opp.raison,
        "score_parts": score_parts(opp.raison),
        "drapeaux": opp.drapeaux,
        "etat": state_of(opp, today),
        "extrait": clean_text(opp.extrait),
        "resume": opp.resume,
    }


def health_row(row: dict[str, Any]) -> dict:
    echecs = int(row.get("echecs") or 0)
    if not row.get("verifie_le"):
        sante = "pas encore vérifiée"
    elif echecs >= 3:
        sante = "cassée"
    elif echecs:
        sante = "en difficulté"
    else:
        sante = "ok"
    return {
        "id": row["id"], "organisation": row["organisation"], "famille": row["famille"] or "",
        "methode": row["methode"], "vitesse": row["vitesse"], "priorite": row["priorite"] or "",
        "url": safe_url(row["url"] or ""), "verifie_le": (row.get("verifie_le") or "")[:16],
        "statut": row.get("statut") or "", "echecs": echecs, "sante": sante,
    }


def refresh_domains(opp: Opportunity, rules: Rules, registry: dict[str, Any]) -> Opportunity:
    """Domaines relus avec les mots actuels de `classify.yaml`."""
    text = f"{opp.titre}\n{opp.extrait}"
    if src := registry.get(opp.source_id):
        text = domain_text(text, src)
    return opp.model_copy(update={"domaines": classify_domains(text, rules)})


def collect(db: Storage, now: datetime, score_cfg: dict[str, Any] | None = None,
            rules: Rules | None = None) -> dict[str, Any]:
    """Données de la page. Avec `score_cfg` (et `rules`), les fiches sont renotées (et leurs
    domaines relus) selon les réglages actuels : un changement de `settings.yaml` ou de
    `classify.yaml` se voit tout de suite sur la page, sans attendre un nouveau passage."""
    today = now.date()
    health = [health_row(r) for r in db.source_health()]
    by_id = {h["id"]: h for h in health}
    known = {registered_domain(h["url"]) for h in health if h["url"]}
    fiches = [refresh_eligibility(o) for o in db.list_opportunities()]
    if rules is not None:
        registry = {src.id: src for src in db.get_sources()}
        fiches = [refresh_domains(o, rules, registry) for o in fiches]
    if score_cfg is not None:
        fiches = [apply_score(o, today, known, score_cfg) for o in fiches]
    opps = [opportunity_row(o, today, by_id) for o in fiches]
    opps.sort(key=lambda o: (-o["score"], o["date_limite"] or "9999"))
    present = {o["type"] for o in opps}
    types = [t for t in SKILL_TYPES if t in present] + sorted(present - set(SKILL_TYPES))
    return {
        "generated": now.strftime("%Y-%m-%d %H:%M"),
        "today": today.isoformat(),
        "opportunities": opps,
        "sources": health,
        "candidates": [
            {"domaine": c["domaine"], "url": safe_url(str(c["url"])), "methode": c["methode"],
             "mentions": c["mentions"], "exemple": c["exemple"] or "",
             "proposition": c["proposition"], "premiere_vue": str(c["premiere_vue"])[:10]}
            for c in db.list_candidates(registry_keys(db))[:CANDIDATES_SHOWN]],
        "types": types,
        "skill_types": SKILL_TYPES,
        "counts": {
            "ouvertes": sum(o["etat"] == "ouverte" for o in opps),
            "total": len(opps),
            "sources": len(health),
            "cassees": sum(h["sante"] == "cassée" for h in health),
        },
    }


def to_script_json(data: Any) -> str:
    """JSON sûr à placer dans une balise <script> (pas de « </script> » possible)."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render(data: dict[str, Any]) -> str:
    env = Environment(loader=FileSystemLoader(TEMPLATES),
                      autoescape=select_autoescape(["html"]))
    return env.get_template("index.html").render(
        counts=data["counts"], generated=data["generated"], data_json=to_script_json(data))


def build_site(db: Storage, out_dir: Path, now: datetime, static_dir: Path | None = None,
               score_cfg: dict[str, Any] | None = None, rules: Rules | None = None) -> Path:
    """Écrit `index.html` dans `out_dir`, après y avoir copié `static_dir` (page de test…)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if static_dir and static_dir.is_dir():
        for item in static_dir.iterdir():
            if item.is_file() and item.suffix in {".html", ".css", ".js", ".png", ".svg"}:
                shutil.copy2(item, out_dir / item.name)
    index = out_dir / "index.html"
    index.write_text(render(collect(db, now, score_cfg, rules)), encoding="utf-8")
    return index
