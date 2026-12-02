"""Tests de F7 (classement) avec les vraies listes de config/classify.yaml."""

import pytest

from crawler.classify import Rules, classify, classify_domains, classify_type, fold
from crawler.models import Opportunity
from tests.conftest import make_source

RULES = Rules.load()


def test_fold_removes_accents():
    assert fold("Sécurité Réseaux") == "securite reseaux"


@pytest.mark.parametrize("text, expected", [
    ("Master en cybersécurité", ["cyber"]),
    ("Machine Learning Engineer, LLM team", ["ia"]),
    ("Cloud Network Engineer (AWS)", ["reseaux", "cloud"]),
    ("Formation CCNA gratuite", ["reseaux"]),
    ("Junior software developer", ["informatique"]),
    ("Comptable senior au Nigeria", ["autre"]),  # « ia » ne doit pas trouver « Nigeria »
])
def test_domains(text, expected):
    assert classify_domains(text, RULES) == expected


def test_type_chosen_among_source_types():
    src = make_source(types="Emploi; Stage")
    assert classify_type("Security Intern", "Summer internship 2027", src, RULES) == "Stage"
    assert classify_type("SOC Analyst", "Full-time position", src, RULES) == "Emploi"
    # Aucun mot trouvé : premier type de la source.
    assert classify_type("Rejoignez-nous", "", src, RULES) == "Emploi"


def test_type_any_for_generalist_source():
    src = make_source(types="Toutes")
    assert classify_type("Hackathon IA 2027", "prizes", src, RULES) == "Compétition"
    assert classify_type("Rien", "", src, RULES) == ""


def test_classify_sets_labels_from_source():
    src = make_source(types="Bourse d'études", famille="Universités et bourses", vitesse="A")
    opp = Opportunity(id="x", titre="Bourse de master en IA", extrait="Fully funded")
    out = classify(opp, src, RULES)
    assert (out.type, out.famille, out.vitesse) == ("Bourse d'études",
                                                    "Universités et bourses", "A")
    assert out.domaines == ["ia"]


def test_rules_from_dict_accepts_new_words():
    rules = Rules.from_dict({"types": {"Emploi": ["poste"]},
                             "domaines": {"cyber": ["sécurité"]}})
    assert classify_domains("Poste en securite", rules) == ["cyber"]


# --- Retour du 2026-12-02 : bourses hors domaine affichées comme « cyber » ou « ia » -----

@pytest.mark.parametrize("text, expected", [
    ("PhD Scholarship in Global Governance and Human Security", ["autre"]),
    ("Food security fellowship", ["autre"]),
    ("Networking opportunities with leaders", ["autre"]),
    ("Infrastructure finance programme", ["autre"]),
    ("Information security bootcamp", ["cyber"]),
    ("ICANN89 Policy Forum Fellowship", ["reseaux"]),
    ("Türkiye Scholarships: engineering and social sciences", ["informatique"]),
    # « it » est un pronom anglais, pas « informatique ».
    ("Apply for it before it closes", ["autre"]),
])
def test_domains_without_overly_broad_words(text, expected):
    assert classify_domains(text, RULES) == expected


def test_keyword_search_query_is_not_the_domain():
    """Un article trouvé en cherchant « cybersecurity » n'est pas pour autant cyber."""
    kw = make_source(id="kw-k20", organisation="Recherche « cybersecurity »", methode="motcle",
                     notes="cyber", types=["Toutes"])
    opp = Opportunity(id="x", titre="WAHO Master's Scholarships in Public Health")
    assert classify(opp, kw, RULES).domaines == ["autre"]
    isoc = make_source(organisation="Internet Society (ISOC)", types=["Fellowship / mentorat"])
    assert classify(opp, isoc, RULES).domaines == ["reseaux"]
