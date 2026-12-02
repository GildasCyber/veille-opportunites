"""Modèles de données validés par Pydantic (lignes du registre)."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# Méthodes de collecte connues (colonne `methode` du registre, en français comme la feuille).
Method = Literal["rss", "api", "html", "navigateur", "mail", "telegram", "reddit", "motcle"]
Speed = Literal["A", "B", "C"]

YES = {"oui", "yes", "true", "1", "o", "y"}
NO = {"non", "no", "false", "0", "n", ""}


def split_list(value: object) -> list[str]:
    """« a; b ;c » -> ["a", "b", "c"] (le séparateur de la feuille est le point-virgule)."""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [part.strip() for part in str(value).split(";") if part.strip()]


def parse_bool(value: object) -> bool:
    text = str(value).strip().lower()
    if text in YES:
        return True
    if text in NO:
        return False
    raise ValueError(f"valeur oui/non attendue, reçu « {value} »")


class Source(BaseModel):
    """Une ligne de l'onglet « Registre »."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    organisation: str = Field(min_length=1)
    famille: str = ""
    types: list[str] = []
    url: str
    methode: Method
    vitesse: Speed
    frequence_min: int = Field(gt=0)
    priorite: str = ""
    actif: bool = True
    region: str = ""
    langue: str = ""
    selecteur: str | None = None
    mots_declencheurs: list[str] = []
    notes: str = ""

    @field_validator("types", "mots_declencheurs", mode="before")
    @classmethod
    def _split(cls, v: object) -> list[str]:
        return split_list(v)

    @field_validator("actif", mode="before")
    @classmethod
    def _bool(cls, v: object) -> bool:
        return parse_bool(v)

    @field_validator("selecteur", mode="before")
    @classmethod
    def _empty_none(cls, v: object) -> object:
        return None if v is None or str(v).strip() == "" else str(v).strip()

    @field_validator("url")
    @classmethod
    def _http_url(cls, v: str) -> str:
        v = v.strip()
        if not v.startswith(("https://", "http://")):
            raise ValueError("l'URL doit commencer par http:// ou https://")
        return v

    @field_validator("vitesse", "methode", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return str(v).strip() if v is not None else v


class Keyword(BaseModel):
    """Une ligne de l'onglet « Mots-clés »."""

    id: str = Field(min_length=1)
    requete: str = Field(min_length=1)
    langue: str = ""
    type: str = ""
    domaine: str = ""
    moteur: str = ""
    actif: bool = True

    @field_validator("actif", mode="before")
    @classmethod
    def _bool(cls, v: object) -> bool:
        return parse_bool(v)


# --- Fiches d'opportunité (section 4, v1) -----------------------------------

Cost = Literal["gratuit", "partiel", "payant", "inconnu"]
Status = Literal["nouveau", "alerté", "postulé", "ignoré", "à préparer", "expiré"]
DOMAINS = ("cyber", "ia", "reseaux", "cloud", "informatique", "autre")


class Eligibility(BaseModel):
    """Qui peut candidater, d'après le texte (vide = inconnu)."""

    regions: list[str] = []  # zones admises repérées : « Burkina Faso », « Afrique », « Monde »…
    exclus: list[str] = []  # restrictions repérées : « US uniquement », « citoyens UE »…
    a_distance: bool | None = None
    age_max: int | None = None
    diplome: str | None = None


class Opportunity(BaseModel):
    """Une fiche structurée (table `opportunities`)."""

    id: str
    titre: str
    organisation: str = ""
    type: str = ""
    famille: str = ""
    vitesse: str = ""
    domaines: list[str] = []
    eligibilite: Eligibility = Field(default_factory=Eligibility)
    cout: Cost = "inconnu"
    langue: str = ""
    ouverture: date | None = None
    date_limite: date | None = None
    debut: date | None = None
    url: str = ""
    source_id: str = ""
    premiere_detection: str = ""  # date ISO de la première détection (F8)
    premiere_source: str = ""
    score: int = 0
    drapeaux: list[str] = []  # « arnaque : … » ou « périmée : … », avec la raison
    statut: Status = "nouveau"
    extrait: str = ""  # texte d'origine, coupé : sert à l'alerte et au tableau de bord
    raison: str = ""  # détail du score, affiché dans l'alerte
    vu_le: str = ""  # dernière fois que la fiche a été revue sur une source
    resume: str = ""  # résumé en français écrit par l'IA (vide sans IA)
    origine: str = ""  # « inventaire » : déjà en ligne au premier passage (pas d'alerte)

    @property
    def short_id(self) -> str:
        """Identifiant court pour les retours Telegram (/postule <id>)."""
        return self.id[:6]
