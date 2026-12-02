from crawler.main import main
from crawler.models import Keyword, Source
from crawler.storage import Storage


def make_source(id_: str, **kw) -> Source:
    base = dict(id=id_, organisation=id_.upper(), url=f"https://{id_}.org", methode="html",
                vitesse="B", frequence_min=30, types="Emploi; Stage")
    base.update(kw)
    return Source.model_validate(base)


def test_schema_has_seven_tables():
    with Storage(":memory:") as db:
        names = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"sources", "keywords", "snapshots", "opportunities", "editions", "alerts",
            "feedback"} <= names


def test_sync_sources_round_trip_and_no_duplicates():
    with Storage(":memory:") as db:
        db.sync_sources([make_source("a"), make_source("b")])
        db.sync_sources([make_source("a"), make_source("b")])  # réimport
        assert db.count("sources") == 2
        a = db.get_sources()[0]
        assert a.types == ["Emploi", "Stage"]


def test_source_removed_from_csv_disappears():
    with Storage(":memory:") as db:
        db.sync_sources([make_source("a"), make_source("b")])
        db.sync_sources([make_source("a")])
        assert [s.id for s in db.get_sources()] == ["a"]


def test_sync_keywords():
    with Storage(":memory:") as db:
        db.sync_keywords([Keyword(id="k1", requete="bourse master", actif="oui")])
        assert db.count("keywords") == 1


def test_import_config_command(tmp_path):
    db_path = tmp_path / "veille.db"
    assert main(["--db", str(db_path), "import-config"]) == 0
    # Toutes les lignes actives du vrai registre sont importées (les inactives non).
    from crawler import config
    from crawler.registry import load_keywords, load_sources

    with Storage(db_path) as db:
        assert db.count("sources") == len(load_sources(config.SOURCES_CSV).items) >= 40
        assert db.count("keywords") == len(load_keywords(config.KEYWORDS_CSV).items) >= 1


# --- Fiches (v1) ---------------------------------------------------------------

def make_opportunity(**kw):
    from crawler.models import Eligibility, Opportunity

    base = dict(id="abcdef123456", titre="Bourse master cybersécurité",
                organisation="Exemple", domaines=["cyber"],
                eligibilite=Eligibility(regions=["Afrique"], a_distance=False),
                cout="gratuit", date_limite="2027-01-15", url="https://ex.org/bourse",
                source_id="ex", premiere_detection="2026-12-01T08:00:00+00:00",
                premiere_source="ex", drapeaux=["périmée : test"])
    base.update(kw)
    return Opportunity.model_validate(base)


def test_opportunity_round_trip():
    from datetime import date

    with Storage(":memory:") as db:
        opp = make_opportunity()
        db.save_opportunity(opp)
        back = db.get_opportunity("abcdef123456")
        assert back == opp
        assert back.date_limite == date(2027, 1, 15)
        assert back.eligibilite.regions == ["Afrique"]
        assert back.short_id == "abcdef"
        assert db.find_by_short_id("ABCDEF") == [opp]


def test_opportunity_status_and_listing():
    with Storage(":memory:") as db:
        db.save_opportunity(make_opportunity())
        db.save_opportunity(make_opportunity(id="999999", titre="Autre",
                                             premiere_detection="2026-11-01T00:00:00+00:00"))
        db.set_status("abcdef123456", "alerté")
        assert db.get_opportunity("abcdef123456").statut == "alerté"
        assert [o.id for o in db.list_opportunities(since="2026-11-15")] == ["abcdef123456"]
        assert [o.id for o in db.list_opportunities(statuses=["nouveau"])] == ["999999"]


def test_has_alert_by_opportunity():
    with Storage(":memory:") as db:
        assert not db.has_alert("abc", "immediat")
        db.record_alert("ex", "telegram", "immediat", "2026-12-01T08:00:00", "abc")
        assert db.has_alert("abc", "immediat")
        assert not db.has_alert("abc", "resume")


def test_v0_database_gets_new_columns(tmp_path):
    """Une base créée par la v0 (sans les colonnes v1) est complétée à l'ouverture."""
    import sqlite3

    path = tmp_path / "v0.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE opportunities (id TEXT PRIMARY KEY, titre TEXT, organisation TEXT,"
                 " type TEXT, famille TEXT, vitesse TEXT, domaines TEXT, eligibilite TEXT,"
                 " cout TEXT, langue TEXT, ouverture TEXT, date_limite TEXT, debut TEXT,"
                 " url TEXT, source_id TEXT, premiere_detection TEXT, premiere_source TEXT,"
                 " score INTEGER, drapeaux TEXT, statut TEXT)")
    conn.commit()
    conn.close()
    with Storage(path) as db:
        db.save_opportunity(make_opportunity(extrait="texte"))
        assert db.get_opportunity("abcdef123456").extrait == "texte"
