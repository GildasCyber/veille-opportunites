"""Tests de F9 : chaque critère du score, chaque drapeau, et les seuils."""

from datetime import date

import pytest

from crawler.config import load_settings
from crawler.models import Eligibility, Opportunity
from crawler.score import alert_level, apply_score, compute, lookalike_of

TODAY = date(2026, 12, 1)
KNOWN = ["microsoft.com", "greenhouse.io", "opportunitydesk.org"]
CFG = load_settings()["score"]


def opp(**kw) -> Opportunity:
    base = dict(id="x", titre="Bourse de master en cybersécurité", type="Bourse d'études",
                vitesse="A", url="https://ex.org/bourse")
    base.update(kw)
    return Opportunity.model_validate(base)


def test_best_case_reaches_100():
    o = opp(eligibilite=Eligibility(regions=["Afrique"]), domaines=["cyber"], cout="gratuit",
            vitesse="B")
    r = compute(o, TODAY, KNOWN, CFG)
    assert r.score == 100 and r.flags == []
    assert r.reason == ("éligibilité 40 (Afrique) · domaine 25 (cyber) · coût 15 (gratuit)"
                        " · urgence 20 (vitesse B)")


@pytest.mark.parametrize("elig, points", [
    (Eligibility(regions=["Burkina Faso"]), 40),
    (Eligibility(a_distance=True), 40),
    (Eligibility(), 20),
    (Eligibility(regions=["Monde"], exclus=["États-Unis uniquement"]), 0),
])
def test_eligibility_points(elig, points):
    base = compute(opp(eligibilite=Eligibility()), TODAY, KNOWN, CFG).score
    assert compute(opp(eligibilite=elig), TODAY, KNOWN, CFG).score - base == points - 20


@pytest.mark.parametrize("domains, points", [(["ia", "cloud"], 25), (["informatique"], 10),
                                             (["autre"], 0), ([], 0)])
def test_domain_points(domains, points):
    assert compute(opp(domaines=domains), TODAY, KNOWN, CFG).score == 20 + points + 4 + 5


@pytest.mark.parametrize("cost, points", [("gratuit", 15), ("partiel", 8), ("inconnu", 4),
                                          ("payant", 0)])
def test_cost_points(cost, points):
    assert compute(opp(cout=cost), TODAY, KNOWN, CFG).score == 20 + 0 + points + 5


@pytest.mark.parametrize("deadline, points", [(date(2026, 12, 5), 20), (date(2026, 12, 25), 10),
                                              (date(2027, 3, 1), 5), (None, 5)])
def test_urgency_points(deadline, points):
    assert compute(opp(date_limite=deadline), TODAY, KNOWN, CFG).score == 20 + 0 + 4 + points


def test_application_fee_is_a_scam_for_a_scholarship_not_for_a_conference():
    text = "Pay the application fee of 50 USD to secure your scholarship"
    assert compute(opp(extrait=text), TODAY, KNOWN, CFG).scam
    conf = opp(type="Conférence / événement", extrait="Registration fee: $200")
    assert not compute(conf, TODAY, KNOWN, CFG).scam


def test_messaging_only_contact():
    assert compute(opp(url="https://wa.me/22670000000"), TODAY, KNOWN, CFG).scam
    no_site = opp(url="", extrait="Envoyez votre CV sur WhatsApp au +226 70 00 00 00")
    assert compute(no_site, TODAY, KNOWN, CFG).scam
    with_site = opp(extrait="Questions ? Rejoignez notre groupe Telegram")
    assert not compute(with_site, TODAY, KNOWN, CFG).scam


def test_guaranteed_promise():
    r = compute(opp(extrait="Visa garanti et admission garantie !"), TODAY, KNOWN, CFG)
    assert r.scam and "visa garanti" in r.flags[0].lower()


def test_lookalike_domain():
    assert lookalike_of("https://careers.micros0ft.com/apply", KNOWN, 85) == "microsoft.com"
    assert lookalike_of("https://careers.microsoft.com/apply", KNOWN, 85) is None
    assert lookalike_of("https://ex.org", KNOWN, 85) is None
    r = compute(opp(url="https://rnicrosoft.com/jobs"), TODAY, KNOWN, CFG)
    assert r.flags == ["arnaque : domaine rnicrosoft.com qui imite microsoft.com"]


def test_expired_is_not_a_scam():
    r = compute(opp(date_limite=date(2026, 11, 1)), TODAY, KNOWN, CFG)
    assert r.expired and not r.scam
    r = compute(opp(titre="Bourse Eiffel 2024 : candidatures"), TODAY, KNOWN, CFG)
    assert r.flags == ["périmée : édition 2024 republiée"]
    assert not compute(opp(titre="Promotion 2025-2027"), TODAY, KNOWN, CFG).expired


def test_apply_score_and_alert_levels():
    best = apply_score(opp(eligibilite=Eligibility(regions=["Afrique"]), domaines=["cyber"],
                           cout="gratuit", vitesse="B"), TODAY, KNOWN, CFG)
    assert (best.score, alert_level(best, CFG)) == (100, "immediat")
    middle = apply_score(opp(domaines=["cyber"]), TODAY, KNOWN, CFG)  # 20+25+4+5 = 54
    assert (middle.score, alert_level(middle, CFG)) == (54, "resume")
    low = apply_score(opp(), TODAY, KNOWN, CFG)  # 20+0+4+5 = 29
    assert alert_level(low, CFG) == "archive"
    expired = apply_score(opp(date_limite=date(2026, 1, 1), domaines=["cyber"]), TODAY)
    assert expired.statut == "expiré" and alert_level(expired) == "exclu"
    scam = apply_score(best.model_copy(update={"extrait": "visa garanti"}), TODAY)
    assert alert_level(scam) == "exclu"
