"""Stockage SQLite (section 4 du cahier des charges).

Les deux premières tables (`sources`, `keywords`) sont la configuration importée des CSV ;
les autres sont écrites par le crawler. Les noms de colonnes suivent le cahier des charges.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from crawler.models import Keyword, Source

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    organisation TEXT NOT NULL,
    famille TEXT,
    types TEXT,              -- liste JSON
    region TEXT,
    url TEXT NOT NULL,
    methode TEXT NOT NULL,
    selecteur TEXT,
    vitesse TEXT NOT NULL,
    frequence_min INTEGER NOT NULL,
    mots_declencheurs TEXT,  -- liste JSON
    langue TEXT,
    priorite TEXT,
    actif INTEGER NOT NULL DEFAULT 1,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS keywords (
    id TEXT PRIMARY KEY,
    requete TEXT NOT NULL,
    langue TEXT,
    type TEXT,
    domaine TEXT,
    moteur TEXT,
    actif INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS snapshots (
    source_id TEXT PRIMARY KEY,
    contenu_normalise TEXT,
    empreinte TEXT,
    etag TEXT,
    last_modified TEXT,
    verifie_le TEXT,
    statut TEXT,
    echecs_consecutifs INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS opportunities (
    id TEXT PRIMARY KEY,
    titre TEXT,
    organisation TEXT,
    type TEXT,
    famille TEXT,
    vitesse TEXT,
    domaines TEXT,
    eligibilite TEXT,
    cout TEXT,
    langue TEXT,
    ouverture TEXT,
    date_limite TEXT,
    debut TEXT,
    url TEXT,
    source_id TEXT,
    premiere_detection TEXT,
    premiere_source TEXT,
    score INTEGER,
    drapeaux TEXT,
    statut TEXT
);
CREATE TABLE IF NOT EXISTS editions (
    programme_id TEXT NOT NULL,
    annee INTEGER NOT NULL,
    ouverture TEXT,
    cloture TEXT,
    source_url TEXT,
    PRIMARY KEY (programme_id, annee)
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id TEXT,
    source_id TEXT,
    canal TEXT NOT NULL,
    niveau TEXT NOT NULL,
    envoyee_le TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id TEXT NOT NULL,
    action TEXT NOT NULL,
    le TEXT NOT NULL
);
"""


@dataclass
class Snapshot:
    """Dernière capture d'une source (table `snapshots`)."""

    source_id: str
    contenu_normalise: str | None = None
    empreinte: str | None = None
    etag: str | None = None
    last_modified: str | None = None
    verifie_le: str | None = None
    statut: str | None = None
    echecs_consecutifs: int = 0


class Storage:
    """Petite couche au-dessus de sqlite3 ; `Storage(":memory:")` pour les tests."""

    def __init__(self, path: str | Path) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Storage:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- Configuration (F1) -------------------------------------------------

    def sync_sources(self, sources: Iterable[Source]) -> int:
        """Remplace la table `sources` par le contenu du registre.

        Une source retirée du CSV disparaît de la table, mais sa capture (`snapshots`)
        est gardée : si elle revient, on ne repart pas d'une page blanche.
        """
        rows = [
            (
                s.id, s.organisation, s.famille, json.dumps(s.types, ensure_ascii=False),
                s.region, s.url, s.methode, s.selecteur, s.vitesse, s.frequence_min,
                json.dumps(s.mots_declencheurs, ensure_ascii=False), s.langue, s.priorite,
                int(s.actif), s.notes,
            )
            for s in sources
        ]
        with self.conn:
            self.conn.execute("DELETE FROM sources")
            self.conn.executemany(
                "INSERT INTO sources (id, organisation, famille, types, region, url, methode,"
                " selecteur, vitesse, frequence_min, mots_declencheurs, langue, priorite,"
                " actif, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def sync_keywords(self, keywords: Iterable[Keyword]) -> int:
        rows = [(k.id, k.requete, k.langue, k.type, k.domaine, k.moteur, int(k.actif))
                for k in keywords]
        with self.conn:
            self.conn.execute("DELETE FROM keywords")
            self.conn.executemany(
                "INSERT INTO keywords (id, requete, langue, type, domaine, moteur, actif)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def get_sources(self) -> list[Source]:
        out = []
        for row in self.conn.execute("SELECT * FROM sources ORDER BY id"):
            data = dict(row)
            data["types"] = json.loads(data["types"] or "[]")
            data["mots_declencheurs"] = json.loads(data["mots_declencheurs"] or "[]")
            data["actif"] = "oui" if data["actif"] else "non"
            out.append(Source.model_validate(data))
        return out

    # --- Captures (F4, F5) -----------------------------------------------------

    def get_snapshot(self, source_id: str) -> Snapshot | None:
        row = self.conn.execute("SELECT * FROM snapshots WHERE source_id = ?",
                                (source_id,)).fetchone()
        return Snapshot(**dict(row)) if row else None

    def save_snapshot(self, snap: Snapshot) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO snapshots (source_id, contenu_normalise, empreinte, etag,"
                " last_modified, verifie_le, statut, echecs_consecutifs)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (snap.source_id, snap.contenu_normalise, snap.empreinte, snap.etag,
                 snap.last_modified, snap.verifie_le, snap.statut, snap.echecs_consecutifs),
            )

    # --- Alertes (F10) ---------------------------------------------------------

    def record_alert(self, source_id: str, channel: str, level: str, sent_at: str,
                     opportunity_id: str | None = None) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO alerts (opportunity_id, source_id, canal, niveau, envoyee_le)"
                " VALUES (?, ?, ?, ?, ?)",
                (opportunity_id, source_id, channel, level, sent_at),
            )

    def count(self, table: str) -> int:
        if table not in {"sources", "keywords", "snapshots", "opportunities", "editions",
                         "alerts", "feedback"}:
            raise ValueError(f"table inconnue : {table}")
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
