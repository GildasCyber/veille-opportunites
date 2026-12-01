"""Chemins par défaut et lecture de config/settings.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
SOURCES_CSV = CONFIG_DIR / "sources.csv"
KEYWORDS_CSV = CONFIG_DIR / "keywords.csv"
SETTINGS_YAML = CONFIG_DIR / "settings.yaml"
DB_PATH = ROOT / "data" / "veille.db"


def load_settings(path: Path = SETTINGS_YAML) -> dict[str, Any]:
    """Lit le fichier de réglages ; renvoie un dictionnaire (vide si le fichier est vide)."""
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}
