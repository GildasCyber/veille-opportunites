"""Modèles de données validés par Pydantic (lignes du registre)."""

from __future__ import annotations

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
