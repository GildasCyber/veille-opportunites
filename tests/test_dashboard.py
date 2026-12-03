"""Tests du tableau de bord (section 6) : page statique, sans réseau."""

import json
import re
from datetime import UTC, date, datetime

from crawler.dashboard.build import build_site, collect, state_of, to_script_json
from crawler.main import main
from crawler.models import Eligibility, Opportunity
from crawler.storage import Snapshot, Storage
from tests.conftest import make_source

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def opp(id: str, score: int, **kw) -> Opportunity:
    base = dict(id=id + "0" * 10, titre=f"Offre {id}", organisation="Org", score=score,
                url=f"https://ex.org/{id}", source_id="ex", type="Emploi",
                premiere_detection="2026-12-01T10:00:00+00:00")
    base.update(kw)
    return Opportunity.model_validate(base)


def fill(db: Storage) -> None:
    db.sync_sources([make_source(id="ex", organisation="Exemple"),
                     make_source(id="bad", organisation="Cassée"),
                     make_source(id="new", organisation="Neuve")])
    db.save_snapshot(Snapshot("ex", verifie_le="2026-12-02T08:40:00+00:00", statut="ok"))
    db.save_snapshot(Snapshot("bad", verifie_le="2026-12-02T08:40:00+00:00",
                              statut="erreur : HTTP 500", echecs_consecutifs=4))
    db.save_opportunity(opp("job", 50))
    db.save_opportunity(opp("bourse", 90, type="Bourse d'études", statut="postulé",
                            date_limite=date(2026, 12, 20),
                            eligibilite=Eligibility(regions=["Afrique"])))
    db.save_opportunity(opp("old", 80, date_limite=date(2026, 11, 1)))
    db.save_opportunity(opp("scam", 75, drapeaux=["arnaque : visa garanti"]))


def test_collect_sorts_by_score_and_hides_private_feedback():
    with Storage(":memory:") as db:
        fill(db)
        data = collect(db, NOW)
    titles = [o["titre"] for o in data["opportunities"]]
    assert titles == ["Offre bourse", "Offre old", "Offre scam", "Offre job"]
    bourse = data["opportunities"][0]
    # « postulé » est un retour privé : la page publique dit seulement « ouverte ».
    assert bourse["etat"] == "ouverte" and "statut" not in bourse
    assert bourse["eligibilite"] == "Afrique" and bourse["source"] == "Exemple"
    assert {o["titre"]: o["etat"] for o in data["opportunities"]}["Offre old"] == "expirée"
    assert data["types"][0] == "Bourse d'études"  # la montée en compétences d'abord
    assert data["counts"] == {"ouvertes": 2, "total": 4, "sources": 3, "cassees": 1}


def test_source_health_states():
    with Storage(":memory:") as db:
        fill(db)
        health = {s["id"]: s["sante"] for s in collect(db, NOW)["sources"]}
    assert health == {"bad": "cassée", "ex": "ok", "new": "pas encore vérifiée"}


def test_state_of_scam_beats_expiry():
    o = opp("x", 70, drapeaux=["arnaque : frais", "périmée : date limite passée"])
    assert state_of(o, NOW.date()) == "écartée"


def test_script_json_cannot_close_the_script_tag():
    text = to_script_json({"titre": "</script><script>alert(1)</script> & co"})
    assert "</script>" not in text and "<" not in text
    assert json.loads(text)["titre"].startswith("</script>")


def test_build_site_writes_page_and_copies_test_page(tmp_path):
    static = tmp_path / "docs"
    static.mkdir()
    (static / "test-page.html").write_text("<p>test</p>", encoding="utf-8")
    (static / "cahier.md").write_text("# privé ? non, mais inutile", encoding="utf-8")
    with Storage(":memory:") as db:
        fill(db)
        db.save_opportunity(opp("xss", 60, titre="<img src=x onerror=alert(1)>",
                                url="javascript:alert(1)"))
        index = build_site(db, tmp_path / "site", NOW, static)
    html = index.read_text(encoding="utf-8")
    assert (tmp_path / "site" / "test-page.html").exists()
    assert not (tmp_path / "site" / "cahier.md").exists()
    assert "<img src=x" not in html and "javascript:" not in html
    assert "Mis à jour le 2026-12-02 09:00" in html
    raw = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)
    data = json.loads(raw.group(1))
    assert len(data["opportunities"]) == 5


def test_cli_dashboard(tmp_path):
    db_path = tmp_path / "veille.db"
    with Storage(db_path) as db:
        fill(db)
    out = tmp_path / "site"
    assert main(["--db", str(db_path), "dashboard", "--out", str(out),
                 "--static", str(tmp_path / "absent")]) == 0
    assert "Veille opportunités" in (out / "index.html").read_text(encoding="utf-8")


def test_rescored_with_current_settings():
    """Une fiche notée avant un changement de réglages est renotée sur la page."""
    with Storage(":memory:") as db:
        fill(db)
        db.save_opportunity(opp("senior", 89, titre="Senior Security Engineer",
                                eligibilite=Eligibility(a_distance=True), domaines=["cyber"]))
        data = collect(db, NOW, {"type_bonus": {"Emploi": -15}, "experience_penalty": 30})
    senior = next(o for o in data["opportunities"] if o["titre"].startswith("Senior"))
    assert senior["score"] < 70 and "expérience exigée" in senior["raison"]


def test_details_carry_everything_needed_to_understand_without_the_link():
    from crawler.dashboard.build import clean_text, score_parts

    parts = score_parts("éligibilité 40 (Afrique) · domaine 25 (cyber)"
                        " · profil +15 (Bourse d'études)"
                        " · expérience exigée -30 (Senior)")
    assert parts[0] == {"critere": "éligibilité", "points": 40, "pourquoi": "Afrique"}
    assert [p["points"] for p in parts] == [40, 25, 15, -30]
    assert clean_text("Ligne  1\n\n  ligne   2 ") == "Ligne 1\nligne 2"
    assert clean_text("mot " * 1000).endswith("…")
    with Storage(":memory:") as db:
        fill(db)
        row = next(o for o in collect(db, NOW)["opportunities"] if o["titre"] == "Offre bourse")
    assert row["elig"]["regions"] == ["Afrique"] and row["source_url"] == "https://ex.org/page"


def test_relay_fiche_reserved_to_another_nationality():
    """Retour du 2026-12-02 : fiche d'un relais, réservée aux Sud-Africains, avec la date
    de publication en guise de texte."""
    with Storage(":memory:") as db:
        fill(db)
        db.save_opportunity(opp(
            "sarao", 89, titre="NRF/SARAO Programme 2027 for young South African graduates.",
            organisation="Recherche « cybersecurity »", source_id="kw-k20-ofa",
            famille="Recherche par mots-clés", type="Formation / bootcamp",
            url="https://www.opportunitiesforafricans.com/nrf-sarao/",
            extrait="NRF/SARAO Programme 2027\nFri, 04 Sep 2026 16:38:59 +0000",
            eligibilite=Eligibility(regions=["Afrique"])))
        data = collect(db, NOW, {})
    row = next(o for o in data["opportunities"] if o["titre"].startswith("NRF"))
    assert row["organisation"] == "opportunitiesforafricans.com" and row["relais"]
    assert row["source"] == "recherche par mots-clés"
    assert row["elig"]["regions"] == [] and "Afrique du Sud" in row["elig"]["exclus"][0]
    assert row["etat"] == "expirée" and "publiée le 2026-09-04" in row["drapeaux"][0]
    assert row["score"] < 89


def test_nationality_restriction_state():
    o = opp("n", 60, eligibilite=Eligibility(exclus=["Réservé aux ressortissants : Kenya"]))
    assert state_of(o, NOW.date()) == "non éligible"


def test_domains_reread_with_current_words():
    """Une fiche classée « cyber » avec l'ancien mot « security » est relue sur la page."""
    from crawler.classify import Rules

    with Storage(":memory:") as db:
        fill(db)
        db.save_opportunity(opp("hs", 70, titre="Scholarship in Human Security",
                                domaines=["cyber"]))
        data = collect(db, NOW, {}, Rules.load())
    row = next(o for o in data["opportunities"] if o["titre"].endswith("Human Security"))
    assert row["domaines"] == ["autre"]


def test_advice_article_state():
    o = opp("g", 44, drapeaux=["article : guide ou conseils, pas une offre (« Guide »)"])
    assert state_of(o, NOW.date()) == "article"


def test_page_forbids_external_loads_and_script_links(tmp_path):
    with Storage(":memory:") as db:
        fill(db)
        index = build_site(db, tmp_path / "site", NOW)
    html = index.read_text(encoding="utf-8")
    csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', html).group(1)
    assert "default-src 'none'" in csp and "connect-src" not in csp  # aucun envoi de données
    assert "function webUrl" in html  # seuls les liens http(s) deviennent cliquables


def test_page_has_inline_favicon(tmp_path):
    with Storage(":memory:") as db:
        fill(db)
        index = build_site(db, tmp_path / "site", NOW)
    html = index.read_text(encoding="utf-8")
    icon = re.search(r'<link rel="icon" type="image/svg\+xml" href="([^"]+)"', html)
    assert icon and icon.group(1).startswith("data:image/svg+xml,")  # aucune requête externe
