from pathlib import Path

import pytest

from crawler.config import KEYWORDS_CSV, SOURCES_CSV
from crawler.models import Source, split_list
from crawler.registry import load_keywords, load_sources

HEADER = (
    "id,organisation,famille,types,url,methode,vitesse,frequence_min,priorite,actif,"
    "region,langue,selecteur,mots_declencheurs,notes\n"
)


def write_csv(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "sources.csv"
    path.write_text(HEADER + body, encoding="utf-8")
    return path


def test_valid_row_is_parsed(tmp_path):
    path = write_csv(
        tmp_path,
        "ex,Exemple,Labos,Emploi; Stage,https://ex.org/jobs,html,B,30,v0,oui,Monde,en,"
        "#jobs,apply; open,note\n",
    )
    result = load_sources(path)
    assert result.errors == []
    (src,) = result.items
    assert src.types == ["Emploi", "Stage"]
    assert src.mots_declencheurs == ["apply", "open"]
    assert src.selecteur == "#jobs"
    assert src.frequence_min == 30


def test_inactive_source_is_ignored(tmp_path):
    path = write_csv(
        tmp_path,
        "a,A,,,https://a.org,html,B,30,v0,oui,,,,,\n"
        "b,B,,,https://b.org,html,B,30,v0,non,,,,,\n",
    )
    result = load_sources(path)
    assert [s.id for s in result.items] == ["a"]
    assert result.skipped_inactive == 1


def test_invalid_row_is_reported_without_stopping(tmp_path):
    path = write_csv(
        tmp_path,
        "bad,Bad,,,ftp://bad.org,html,Z,0,v0,oui,,,,,\n"
        "good,Good,,,https://good.org,rss,C,60,v1,oui,,,,,\n",
    )
    result = load_sources(path)
    assert [s.id for s in result.items] == ["good"]
    assert len(result.errors) == 1
    assert result.errors[0].startswith("ligne 2 (bad)")


def test_duplicate_id_is_reported(tmp_path):
    path = write_csv(
        tmp_path,
        "a,A,,,https://a.org,html,B,30,v0,oui,,,,,\n"
        "a,A bis,,,https://a2.org,html,B,30,v0,oui,,,,,\n",
    )
    result = load_sources(path)
    assert len(result.items) == 1
    assert "double" in result.errors[0]


def test_empty_selector_becomes_none():
    src = Source(id="x", organisation="X", url="https://x.org", methode="html",
                 vitesse="A", frequence_min=10, selecteur="  ")
    assert src.selecteur is None


@pytest.mark.parametrize(("raw", "expected"), [("a; b ;c", ["a", "b", "c"]), ("", []),
                                               (None, [])])
def test_split_list(raw, expected):
    assert split_list(raw) == expected


def test_real_registry_loads_without_errors():
    """Le vrai registre du dépôt doit rester valide : ce test protège contre une faute de frappe."""
    sources = load_sources(SOURCES_CSV)
    keywords = load_keywords(KEYWORDS_CSV)
    assert sources.errors == []
    assert keywords.errors == []
    assert sum(1 for s in sources.items if s.priorite == "v0") >= 11
    # Actives + inactives (actif = non) : aucune ligne ne doit se perdre.
    assert len(keywords.items) + keywords.skipped_inactive >= 20
