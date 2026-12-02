"""Tableau de bord (section 6) : une page statique publiée sur GitHub Pages.

La page est un seul fichier HTML. Les fiches y sont rangées en JSON ; quelques lignes de
JavaScript les filtrent et les trient dans le navigateur, sans serveur.

Le dépôt est public, donc la page aussi : on n'y met que des offres publiques. Les suites
données par l'utilisateur (/postule, /ignore, /prepare) restent privées : la page montre
seulement si une fiche est ouverte, expirée ou écartée.
"""

from __future__ import annotations

import json
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from crawler.models import Opportunity
from crawler.score import EXPIRED, SCAM, apply_score
from crawler.storage import Storage
from crawler.urls import registered_domain

TEMPLATES = Path(__file__).parent / "templates"
EXCERPT_MAX = 400

# Ordre d'affichage des types : la montée en compétences d'abord.
SKILL_TYPES = ["Formation / bootcamp", "Certification", "Bourse d'études",
               "Fellowship / mentorat", "Compétition", "Stage"]


def state_of(opp: Opportunity, today: date) -> str:
    """« ouverte », « expirée » ou « écartée » (arnaque), sans révéler les retours privés."""
    if any(f.startswith(SCAM) for f in opp.drapeaux):
        return "écartée"
    expired = (opp.statut == "expiré" or any(f.startswith(EXPIRED) for f in opp.drapeaux)
               or (opp.date_limite is not None and opp.date_limite < today))
    return "expirée" if expired else "ouverte"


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


def opportunity_row(opp: Opportunity, today: date, source_names: dict[str, str]) -> dict:
    excerpt = " ".join(opp.extrait.split())
    if len(excerpt) > EXCERPT_MAX:
        excerpt = excerpt[:EXCERPT_MAX].rsplit(" ", 1)[0] + "…"
    return {
        "id": opp.short_id,
        "titre": opp.titre,
        "organisation": opp.organisation,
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
        "source": source_names.get(opp.source_id, opp.source_id),
        "detection": opp.premiere_detection[:10],
        "score": opp.score,
        "raison": opp.raison,
        "drapeaux": opp.drapeaux,
        "etat": state_of(opp, today),
        "extrait": excerpt,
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


def collect(db: Storage, now: datetime,
            score_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Données de la page. Avec `score_cfg`, les fiches sont renotées selon les réglages
    actuels : un changement de `settings.yaml` se voit tout de suite sur la page."""
    today = now.date()
    health = [health_row(r) for r in db.source_health()]
    names = {h["id"]: h["organisation"] for h in health}
    known = {registered_domain(h["url"]) for h in health if h["url"]}
    fiches = db.list_opportunities()
    if score_cfg is not None:
        fiches = [apply_score(o, today, known, score_cfg) for o in fiches]
    opps = [opportunity_row(o, today, names) for o in fiches]
    opps.sort(key=lambda o: (-o["score"], o["date_limite"] or "9999"))
    present = {o["type"] for o in opps}
    types = [t for t in SKILL_TYPES if t in present] + sorted(present - set(SKILL_TYPES))
    return {
        "generated": now.strftime("%Y-%m-%d %H:%M"),
        "today": today.isoformat(),
        "opportunities": opps,
        "sources": health,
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
               score_cfg: dict[str, Any] | None = None) -> Path:
    """Écrit `index.html` dans `out_dir`, après y avoir copié `static_dir` (page de test…)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if static_dir and static_dir.is_dir():
        for item in static_dir.iterdir():
            if item.is_file() and item.suffix in {".html", ".css", ".js", ".png", ".svg"}:
                shutil.copy2(item, out_dir / item.name)
    index = out_dir / "index.html"
    index.write_text(render(collect(db, now, score_cfg)), encoding="utf-8")
    return index
