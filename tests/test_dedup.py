"""Tests de F8 (dédoublonnage)."""

from datetime import UTC, date, datetime

from crawler.dedup import deduplicate, find_duplicate, is_duplicate, merge
from crawler.models import Eligibility, Opportunity
from crawler.storage import Storage

NOW = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)
RELAYS = ["Sites relais"]


def opp(**kw) -> Opportunity:
    base = dict(id="a1", titre="Anthropic Fellows Program 2027", organisation="Anthropic",
                famille="Labos d'IA", source_id="anthropic-jobs",
                url="https://job-boards.greenhouse.io/anthropic/jobs/1",
                premiere_detection="2026-12-01T08:00:00+00:00", premiere_source="anthropic-jobs",
                vu_le="2026-12-01T08:00:00+00:00")
    base.update(kw)
    return Opportunity.model_validate(base)


def relay(**kw) -> Opportunity:
    base = dict(id="r1", titre="Anthropic Fellows Program 2027 (Fully Funded)",
                organisation="Opportunity Desk", famille="Sites relais",
                source_id="opportunitydesk",
                url="https://opportunitydesk.org/2026/12/02/anthropic-fellows",
                extrait="Anthropic invites applications…", cout="gratuit",
                premiere_detection="2026-12-02T09:00:00+00:00", premiere_source="opportunitydesk",
                vu_le="2026-12-02T09:00:00+00:00")
    base.update(kw)
    return Opportunity.model_validate(base)


def test_relay_matches_official_by_title_and_cited_organisation():
    assert is_duplicate(relay(), opp())


def test_same_source_different_urls_are_different_offers():
    a = opp(titre="Security Engineer, Cloud")
    b = opp(id="a2", titre="Security Engineer, Cloud ", url="https://x/2")
    assert not is_duplicate(b, a)


def test_different_titles_are_not_merged():
    assert not is_duplicate(relay(titre="Google Africa Scholarship"), opp())
    assert find_duplicate(relay(titre="Autre chose"), [opp()]) is None


def test_merge_keeps_first_detection_and_fills_gaps():
    old = opp(eligibilite=Eligibility(regions=["Monde"]), domaines=["informatique"])
    new = relay(date_limite=date(2027, 1, 10), domaines=["ia"],
                eligibilite=Eligibility(regions=["Afrique"], a_distance=True))
    merged = merge(old, new, RELAYS)
    assert merged.id == "a1"
    assert merged.premiere_detection == "2026-12-01T08:00:00+00:00"
    assert merged.premiere_source == "anthropic-jobs"
    assert merged.url.startswith("https://job-boards.greenhouse.io")  # lien officiel gardé
    assert merged.date_limite == date(2027, 1, 10)
    assert merged.cout == "gratuit"
    assert merged.eligibilite.regions == ["Monde", "Afrique"]
    assert merged.eligibilite.a_distance is True
    assert merged.domaines == ["ia"]
    assert merged.vu_le == "2026-12-02T09:00:00+00:00"


def test_official_link_replaces_relay_link_but_first_detection_stays():
    merged = merge(relay(), opp(), RELAYS)
    assert merged.url == "https://job-boards.greenhouse.io/anthropic/jobs/1"
    assert merged.source_id == "anthropic-jobs" and merged.famille == "Labos d'IA"
    assert merged.premiere_source == "opportunitydesk"


def test_deduplicate_against_database():
    with Storage(":memory:") as db:
        first, is_new = deduplicate(db, opp(), NOW, RELAYS)
        assert is_new
        db.save_opportunity(first)
        again, is_new = deduplicate(db, opp(vu_le="2026-12-03T08:00:00+00:00"), NOW, RELAYS)
        assert not is_new and again.vu_le == "2026-12-03T08:00:00+00:00"
        merged, is_new = deduplicate(db, relay(), NOW, RELAYS)
        assert not is_new and merged.id == "a1"


def test_old_fiches_are_not_compared():
    with Storage(":memory:") as db:
        db.save_opportunity(opp(premiere_detection="2025-01-01T00:00:00+00:00",
                                vu_le="2025-01-01T00:00:00+00:00"))
        _, is_new = deduplicate(db, relay(), NOW, RELAYS)
        assert is_new


def test_short_titles_must_match_entirely():
    from crawler.dedup import title_similarity

    assert title_similarity("Security Engineer", "Senior Security Engineer") < 90
    assert title_similarity("Bourse Mastercard Foundation 2027",
                            "Bourse Mastercard Foundation 2027 : candidatures ouvertes") == 100
