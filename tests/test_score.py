"""Tests de F9 : chaque critère du score, chaque drapeau, et les seuils."""

from datetime import date

import pytest

from crawler.config import load_settings
from crawler.models import Eligibility, Opportunity
from crawler.score import alert_level, apply_score, compute, lookalike_of

TODAY = date(2026, 12, 1)
KNOWN = ["microsoft.com", "greenhouse.io", "opportunitydesk.org"]
# Critères de base du cahier des charges (section 5), sans le bonus de profil.
CFG = {k: v for k, v in load_settings()["score"].items()
       if k not in ("type_bonus", "experience_penalty")}
PROFILE = load_settings()["score"]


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


# --- Profil : monter en compétences d'abord ------------------------------------------

def test_skill_building_types_get_a_bonus_and_jobs_a_malus():
    base = compute(opp(), TODAY, KNOWN, CFG).score
    assert compute(opp(type="Formation / bootcamp"), TODAY, KNOWN, PROFILE).score == base + 15
    r = compute(opp(type="Emploi"), TODAY, KNOWN, PROFILE)
    assert r.score == base - 15 and "profil -15 (Emploi)" in r.reason


@pytest.mark.parametrize("title, extra, penalised", [
    ("Senior Security Engineer", "", True),
    ("Security Engineer", "5+ years of experience in detection", True),
    ("Ingénieur cloud", "3 ans d'expérience minimum", True),
    ("Engineering Manager, Cloud", "", True),
    ("Security Engineer", "Remote", False),
    ("Junior SOC Analyst", "2+ years experience nice to have", False),
    ("Anthropic Fellows Program, AI Security", "lead researchers", False),
    ("Security Intern", "", False),
])
def test_experience_penalty(title, extra, penalised):
    o = opp(type="Emploi", titre=title, extrait=extra)
    r = compute(o, TODAY, KNOWN, PROFILE)
    assert ("expérience exigée" in r.reason) is penalised


def test_senior_job_no_longer_immediate_but_scholarship_is():
    best = dict(eligibilite=Eligibility(regions=["Afrique"]), domaines=["cyber"], vitesse="B")
    senior = apply_score(opp(type="Emploi", titre="Senior Security Engineer", **best),
                         TODAY, KNOWN, PROFILE)
    assert alert_level(senior, PROFILE) != "immediat"
    bourse = apply_score(opp(type="Bourse d'études", cout="gratuit", vitesse="A",
                             eligibilite=Eligibility(regions=["Afrique"]), domaines=["cyber"]),
                         TODAY, KNOWN, PROFILE)
    assert bourse.score == 100 and alert_level(bourse, PROFILE) == "immediat"


def test_old_feed_article_without_deadline_is_stale():
    """Retour du 2026-12-02 : un article relais de septembre, sans date limite, n'est
    plus une offre actuelle."""
    old = opp(titre="Programme 2027", extrait="Programme 2027\nFri, 04 Sep 2026 16:38:59 +0000")
    r = compute(old, TODAY, KNOWN, PROFILE)
    assert r.expired and "publiée le 2026-09-04 (il y a 88 jours)" in r.flags[0]
    recent = opp(extrait="Titre\nMon, 23 Nov 2026 10:00:00 +0000")
    assert not compute(recent, TODAY, KNOWN, PROFILE).expired
    with_deadline = opp(extrait=old.extrait, date_limite=date(2027, 1, 15))
    assert not compute(with_deadline, TODAY, KNOWN, PROFILE).expired
    assert not compute(old, TODAY, KNOWN, {**PROFILE, "stale_after_days": 0}).expired


def test_academic_year_already_started_without_deadline():
    o = opp(titre="WAHO 2026/2027 Doctoral and Master's Scholarships")
    r = compute(o, TODAY, KNOWN, PROFILE)
    assert r.expired and "année universitaire 2026/2027 déjà commencée" in r.flags[0]
    assert not compute(opp(titre="Bourse 2027-2028"), TODAY, KNOWN, PROFILE).expired
    later = opp(titre="WAHO 2026/2027 Scholarships", date_limite=date(2027, 1, 10))
    assert not compute(later, TODAY, KNOWN, PROFILE).expired


@pytest.mark.parametrize("title, article", [
    ("Bourse CSC : Voici comment la décrocher", True),
    ("Bourse MEXT : Guide complet de candidature", True),
    ("12 sites pour trouver un stage en France et à l’étranger", True),
    ("Bourses d’études disponibles en octobre 2026", True),
    ("21 Hot Job Opportunities Currently Open – November 7, 2026", True),
    ("How to Write a Winning Cover Letter: 10 Practical Tips", True),
    ("Erasmus Mundus CYBERUS", False),
    ("Google Developer Student Clubs Lead 2027", False),
    ("Mastercard Foundation Scholars", False),
])
def test_advice_articles_are_not_offers(title, article):
    """Retour du 2026-12-02 : les guides de LeBoursier apparaissaient comme des bourses."""
    r = compute(opp(titre=title), TODAY, KNOWN, PROFILE)
    assert any(f.startswith("article") for f in r.flags) is article
    if article:
        assert alert_level(opp(titre=title, drapeaux=r.flags), PROFILE) == "exclu"
