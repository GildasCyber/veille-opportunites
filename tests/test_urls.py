"""Tests de la normalisation d'URL et de l'identifiant de fiche."""

from crawler.urls import normalize_url, opportunity_id, registered_domain


def test_normalize_url_removes_noise():
    assert normalize_url("http://WWW.Ex.org/a/?utm_source=x&b=2&fbclid=z#top") == \
        "https://ex.org/a?b=2"
    assert normalize_url("https://ex.org/a?b=2&a=1") == normalize_url("https://ex.org/a?a=1&b=2")
    assert normalize_url("") == ""


def test_registered_domain():
    assert registered_domain("https://careers.microsoft.com/x") == "microsoft.com"
    assert registered_domain("https://www.dgcob.gov.bf/") == "dgcob.gov.bf"
    assert registered_domain("https://jobs.ex.co.uk/") == "ex.co.uk"


def test_opportunity_id_same_page_same_id():
    a = opportunity_id("https://ex.org/job/1?utm_medium=mail")
    assert a == opportunity_id("http://www.ex.org/job/1/")
    assert len(a) == 16
    # Même page, deux annonces différentes : deux identifiants.
    page = "https://ex.org"
    assert opportunity_id(page, "Bourse A") != opportunity_id(page, "Bourse B")
    assert opportunity_id(page, "Bourse  A") == opportunity_id(page, "bourse a")
