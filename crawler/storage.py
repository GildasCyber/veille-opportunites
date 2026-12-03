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

from crawler.models import Keyword, Opportunity, Source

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
    statut TEXT,
    extrait TEXT,
    raison TEXT,
    vu_le TEXT,
    resume TEXT,
    origine TEXT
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
CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,   -- petites valeurs à garder d'un run à l'autre
    value TEXT
);
CREATE TABLE IF NOT EXISTS candidates (
    domaine TEXT PRIMARY KEY,   -- F12 : site cité par les relais, absent du registre
    url TEXT NOT NULL,          -- lien vu dans une annonce
    methode TEXT NOT NULL,      -- html, ou api pour un ATS reconnu
    proposition TEXT NOT NULL,  -- ligne prête à coller dans config/sources.csv
    exemple TEXT,               -- titre d'une annonce qui le cite
    mentions INTEGER NOT NULL DEFAULT 1,
    premiere_vue TEXT NOT NULL,
    derniere_vue TEXT NOT NULL,
    annoncee_le TEXT            -- envoyée dans un résumé quotidien
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id TEXT NOT NULL,
    action TEXT NOT NULL,
    le TEXT NOT NULL
);
"""

# Colonnes ajoutées en v1 : `_migrate` les crée dans une base de la v0.
NEW_COLUMNS = {"opportunities": ["extrait", "raison", "vu_le", "resume", "origine"]}
OPPORTUNITY_COLUMNS = list(Opportunity.model_fields)
JSON_FIELDS = {"domaines", "eligibilite", "drapeaux"}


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
        self._migrate()

    def _migrate(self) -> None:
        """Ajoute les colonnes apparues après la création d'une base existante.

        La base de la v0 vit dans le cache d'Actions : on la complète au lieu de la recréer.
        """
        present = {row["name"] for row in self.conn.execute("PRAGMA table_info(opportunities)")}
        with self.conn:
            for column in NEW_COLUMNS["opportunities"]:
                if column not in present:
                    self.conn.execute(f"ALTER TABLE opportunities ADD COLUMN {column} TEXT")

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

    def get_keywords(self) -> list[Keyword]:
        rows = self.conn.execute("SELECT * FROM keywords ORDER BY id").fetchall()
        return [Keyword.model_validate({**dict(r), "actif": "oui" if r["actif"] else "non"})
                for r in rows]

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

    def failing_sources(self, min_failures: int) -> list[tuple[str, int, str]]:
        """Sources actives en échec depuis au moins `min_failures` vérifications."""
        rows = self.conn.execute(
            "SELECT s.source_id, s.echecs_consecutifs, s.statut FROM snapshots s"
            " JOIN sources r ON r.id = s.source_id"
            " WHERE s.echecs_consecutifs >= ? ORDER BY s.echecs_consecutifs DESC, s.source_id",
            (min_failures,),
        ).fetchall()
        return [(r[0], r[1], r[2] or "") for r in rows]

    def source_health(self) -> list[dict[str, object]]:
        """Sources actives avec leur dernière vérification (tableau de bord, F13)."""
        rows = self.conn.execute(
            "SELECT r.id, r.organisation, r.famille, r.methode, r.vitesse, r.priorite, r.url,"
            " s.verifie_le, s.statut, COALESCE(s.echecs_consecutifs, 0) AS echecs"
            " FROM sources r LEFT JOIN snapshots s ON s.source_id = r.id"
            " WHERE r.actif = 1 ORDER BY r.id"
        ).fetchall()
        return [dict(r) for r in rows]

    # --- Alertes (F10) ---------------------------------------------------------

    def record_alert(self, source_id: str, channel: str, level: str, sent_at: str,
                     opportunity_id: str | None = None) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO alerts (opportunity_id, source_id, canal, niveau, envoyee_le)"
                " VALUES (?, ?, ?, ?, ?)",
                (opportunity_id, source_id, channel, level, sent_at),
            )

    def has_alert(self, opportunity_id: str, level: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM alerts WHERE opportunity_id = ? AND niveau = ? LIMIT 1",
            (opportunity_id, level),
        ).fetchone()
        return row is not None

    # --- Fiches (F6 à F9) ------------------------------------------------------

    def save_opportunity(self, opp: Opportunity) -> None:
        """Crée ou remplace une fiche (la fusion avec une fiche existante est faite par F8)."""
        data = opp.model_dump(mode="json")
        values = [json.dumps(data[c], ensure_ascii=False) if c in JSON_FIELDS else data[c]
                  for c in OPPORTUNITY_COLUMNS]
        columns = ", ".join(OPPORTUNITY_COLUMNS)
        marks = ", ".join("?" for _ in OPPORTUNITY_COLUMNS)
        with self.conn:
            self.conn.execute(
                f"INSERT OR REPLACE INTO opportunities ({columns}) VALUES ({marks})",  # noqa: S608
                values,
            )

    def _row_to_opportunity(self, row: sqlite3.Row) -> Opportunity:
        data = {k: row[k] for k in OPPORTUNITY_COLUMNS}
        for key in JSON_FIELDS:
            data[key] = json.loads(data[key]) if data[key] else None
        return Opportunity.model_validate({k: v for k, v in data.items() if v is not None})

    def get_opportunity(self, opportunity_id: str) -> Opportunity | None:
        row = self.conn.execute("SELECT * FROM opportunities WHERE id = ?",
                                (opportunity_id,)).fetchone()
        return self._row_to_opportunity(row) if row else None

    def find_by_short_id(self, short_id: str) -> list[Opportunity]:
        rows = self.conn.execute("SELECT * FROM opportunities WHERE id LIKE ?",
                                 (short_id.lower() + "%",)).fetchall()
        return [self._row_to_opportunity(r) for r in rows]

    def list_opportunities(self, since: str | None = None,
                           statuses: Iterable[str] | None = None) -> list[Opportunity]:
        """Fiches vues depuis `since` (date ISO), éventuellement filtrées par statut."""
        query, params = "SELECT * FROM opportunities WHERE 1 = 1", []
        if since:
            query += " AND COALESCE(NULLIF(vu_le, ''), premiere_detection) >= ?"
            params.append(since)
        if statuses is not None:
            wanted = list(statuses)
            query += f" AND statut IN ({', '.join('?' for _ in wanted)})"
            params += wanted
        rows = self.conn.execute(query + " ORDER BY premiere_detection", params).fetchall()
        return [self._row_to_opportunity(r) for r in rows]

    def set_status(self, opportunity_id: str, status: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE opportunities SET statut = ? WHERE id = ?",
                              (status, opportunity_id))

    # --- Retours de l'utilisateur ------------------------------------------------

    def record_feedback(self, opportunity_id: str, action: str, at: str) -> None:
        with self.conn:
            self.conn.execute("INSERT INTO feedback (opportunity_id, action, le) VALUES (?, ?, ?)",
                              (opportunity_id, action, at))

    # --- Sources candidates (F12) -------------------------------------------

    def record_candidate(self, domaine: str, url: str, methode: str, proposition: str,
                         exemple: str, at: str) -> None:
        """Nouvelle mention d'un site candidat : créé, ou compteur augmenté."""
        with self.conn:
            self.conn.execute(
                "INSERT INTO candidates (domaine, url, methode, proposition, exemple, mentions,"
                " premiere_vue, derniere_vue) VALUES (?, ?, ?, ?, ?, 1, ?, ?)"
                " ON CONFLICT(domaine) DO UPDATE SET mentions = mentions + 1,"
                " derniere_vue = excluded.derniere_vue",
                (domaine, url, methode, proposition, exemple, at, at))

    def list_candidates(self, exclude: set[str] | None = None) -> list[dict[str, object]]:
        """Candidats, les plus cités d'abord ; `exclude` : domaines entrés depuis au registre."""
        rows = self.conn.execute(
            "SELECT * FROM candidates ORDER BY mentions DESC, premiere_vue").fetchall()
        return [dict(r) for r in rows if r["domaine"] not in (exclude or set())]

    def mark_candidates_announced(self, domaines: list[str], at: str) -> None:
        with self.conn:
            self.conn.executemany("UPDATE candidates SET annoncee_le = ? WHERE domaine = ?",
                                  [(at, d) for d in domaines])

    def get_state(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_state(self, key: str, value: str) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO state (key, value) VALUES (?, ?)",
                              (key, value))

    def count(self, table: str) -> int:
        if table not in {"sources", "keywords", "snapshots", "opportunities", "editions",
                         "alerts", "feedback"}:
            raise ValueError(f"table inconnue : {table}")
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
