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
    with Storage(db_path) as db:
        assert db.count("sources") >= 70
        assert db.count("keywords") >= 20
