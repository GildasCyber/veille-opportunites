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
