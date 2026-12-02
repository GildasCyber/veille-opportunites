"""Tests de F6 (extraction par règles), sur des textes d'annonces FR/EN."""

from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import yaml

from crawler.collectors.base import Item
from crawler.detect import Change
from crawler.extract import (
    Candidate,
    candidate_from_page,
    candidates_from_items,
    detect_language,
    extract,
    extract_dates,
)
from tests.conftest import make_source

CASES = yaml.safe_load((Path(__file__).parent / "fixtures/extract/cases.yaml")
                       .read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
ELIGIBILITY_FIELDS = {"regions", "exclus", "a_distance", "age_max", "diplome"}


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_extract_cases(case):
    src = make_source(langue="en")
    opp = extract(Candidate(src, "Titre", "https://ex.org/a", case["text"]), NOW)
    for key, expected in case["expect"].items():
        holder = opp.eligibilite if key in ELIGIBILITY_FIELDS else opp
        actual = getattr(holder, key)
        assert actual == expected, f"{key} : {actual!r} au lieu de {expected!r}"


def test_nearest_role_word_wins():
    text = "Applications open on 1 December 2026, deadline: 15 January 2027"
    assert extract_dates(text) == {"ouverture": date(2026, 12, 1),
                                   "date_limite": date(2027, 1, 15)}


def test_invalid_dates_are_ignored():
    assert extract_dates("Deadline: 31/02/2027") == {}


def test_language_detection():
    assert detect_language("La date limite pour la bourse est le 3 mars") == "fr"
    assert detect_language("The deadline for the program is March 3") == "en"
    assert detect_language("CTF 2027", default="en") == "en"


def test_candidates_from_items_keep_item_url():
    src = make_source(methode="api", url="https://api.ex.org/jobs")
    cands = candidates_from_items(src, [Item("SOC Analyst", "https://ex.org/j/1", "Remote")])
    assert cands[0].url == "https://ex.org/j/1"
    assert cands[0].text == "SOC Analyst\nRemote"
    assert not cands[0].page_level


def test_page_change_points_to_page_with_title_in_id():
    src = make_source(url="https://ex.org/bootcamp")
    change = Change(first_seen=False, changed=True,
                    added=["Nouveau", "Candidatures ouvertes jusqu'au 10 janvier 2027"])
    cand = candidate_from_page(src, change)
    assert cand.page_level and cand.url == "https://ex.org/bootcamp"
    assert cand.title == "Candidatures ouvertes jusqu'au 10 janvier 2027"
    opp = extract(cand, NOW)
    assert opp.date_limite == date(2027, 1, 10)
    assert opp.source_id == opp.premiere_source == "ex"
    assert opp.premiere_detection == "2026-12-01T08:00:00+00:00"
    other = extract(candidate_from_page(src, Change(False, True, added=["Autre annonce longue"])),
                    NOW)
    assert other.id != opp.id  # deux annonces sur la même page = deux fiches


# --- Offres réservées à une nationalité, date de publication (retour du 2026-12-02) -----

@pytest.mark.parametrize("text, regions, exclus", [
    ("NRF/SARAO Graduate In-Training Programme 2027 for young South African graduates.",
     [], ["Réservé aux ressortissants : Afrique du Sud"]),
    ("Grant for Nigerian startups", [], ["Réservé aux ressortissants : Nigeria"]),
    ("Programme réservé aux jeunes Sénégalais.", [], ["Réservé aux ressortissants : Sénégal"]),
    # Une région large en plus : ce n'est pas une restriction.
    ("Open to all Africans, including Nigerian students", ["Afrique"], []),
    ("Conference in South Africa for African researchers", ["Afrique"], []),
    ("Bourse pour étudiants burkinabè et ivoiriens", ["Burkina Faso"], []),
    # « Indian Ocean » n'est pas une nationalité.
    ("Indian Ocean research fellowship", [], []),
])
def test_nationality_restrictions(text, regions, exclus):
    from crawler.extract import extract_eligibility

    e = extract_eligibility(text)
    assert e.regions == regions and e.exclus == exclus


def test_refresh_eligibility_fixes_old_fiches():
    from crawler.extract import refresh_eligibility
    from crawler.models import Eligibility, Opportunity

    old = Opportunity(id="x", titre="Programme 2027 for young South African graduates.",
                      eligibilite=Eligibility(regions=["Afrique"]))
    new = refresh_eligibility(old)
    assert new.eligibilite.regions == []
    assert new.eligibilite.exclus == ["Réservé aux ressortissants : Afrique du Sud"]
    fine = Opportunity(id="y", titre="Bourse pour les Africains",
                       eligibilite=Eligibility(regions=["Afrique"]))
    assert refresh_eligibility(fine) == fine


def test_published_date_from_feed_lines():
    from crawler.extract import published_date

    assert published_date("Titre\nFri, 04 Sep 2026 16:38:59 +0000") == date(2026, 9, 4)
    assert published_date("Titre\n2026-09-04") == date(2026, 9, 4)
    assert published_date("Deadline 2026-09-04, apply now") is None


def test_keyword_source_organisation_is_the_site_found():
    src = make_source(id="kw-k20", organisation="Recherche « cybersecurity »", methode="motcle")
    item = Item("Cyber bootcamp", "https://www.opportunitiesforafricans.com/cyber/")
    opp = extract(candidates_from_items(src, [item])[0], NOW)
    assert opp.organisation == "opportunitiesforafricans.com"


def test_explicit_nationality_beats_africa_in_a_name():
    """« Airtel Africa » est un nom : « for young Nigerians » décide."""
    from crawler.extract import extract_eligibility

    e = extract_eligibility("Airtel Africa Foundation Tech Fellowship Undergraduate "
                            "Scholarship for young Nigerians. (Fully Funded)")
    assert e.regions == [] and e.exclus == ["Réservé aux ressortissants : Nigeria"]
    assert extract_eligibility("Bootcamp for Nigerians and Burkinabè").exclus == []
