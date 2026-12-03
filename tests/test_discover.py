"""F12 — Découverte de sources candidates : liens simulés, jamais Internet."""

from datetime import UTC, datetime

from crawler.article import article_links, discover
from crawler.classify import Rules
from crawler.dashboard.build import collect as dashboard
from crawler.discover import ats_candidate, find_candidates, known_ats
from crawler.models import Opportunity
from crawler.notify.digest import collect as digest_collect
from crawler.notify.digest import format_digest
from crawler.pipeline import RunContext
from crawler.storage import Storage
from tests.conftest import make_source

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
RELAY = "https://www.opportunitiesforafricans.com/sterling-google/"
LINKS = [
    "https://www.sterling.ng/google-career-certificates/?utm_source=ofa",
    "https://www.facebook.com/sharer.php?u=x",
    "https://www.opportunitiesforafricans.com/category/scholarships/",
    "https://job-boards.greenhouse.io/deepmind/jobs/123",
    "https://jobs.lever.co/andela/abc",
    "https://bit.ly/3xyz",
    "mailto:contact@sterling.ng",
    "https://www.sterling.ng/apply",
]


def test_official_links_become_candidates_relay_and_social_do_not():
    found = {c.domaine: c for c in find_candidates(LINKS, RELAY, known_domains=set())}
    assert set(found) == {"sterling.ng", "greenhouse:deepmind", "lever:andela"}
    assert found["sterling.ng"].url == "https://www.sterling.ng/google-career-certificates/"
    assert found["sterling.ng"].methode == "html"
    assert found["greenhouse:deepmind"].url_source == \
        "https://boards-api.greenhouse.io/v1/boards/deepmind/jobs"
    assert found["lever:andela"].url_source == "https://api.lever.co/v0/postings/andela?mode=json"


def test_known_sources_are_not_proposed_again():
    known = {"sterling.ng"} | known_ats(["https://boards-api.greenhouse.io/v1/boards/deepmind/jobs"])
    found = {c.domaine for c in find_candidates(LINKS, RELAY, known)}
    assert found == {"lever:andela"}


def test_ats_patterns():
    assert ats_candidate("https://jobs.ashbyhq.com/openai/123").url_source == \
        "https://api.ashbyhq.com/posting-api/job-board/openai"
    assert ats_candidate("https://acme.recruitee.com/o/dev").url_source == \
        "https://acme.recruitee.com/api/offers/"
    assert ats_candidate("https://apply.workable.com/huggingface/j/1").domaine == \
        "workable:huggingface"
    assert ats_candidate("https://www.sterling.ng/") is None


def test_csv_line_is_ready_for_the_registry():
    c = ats_candidate("https://jobs.lever.co/andela/abc")
    line = c.csv_line("Andela, Technical Leadership Program")
    fields = line.split(",")
    assert len(fields) == 15 and fields[0] == "lever-andela" and fields[5] == "api"
    assert fields[1] == "Andela"  # le nom du compte, pas le titre de l'annonce
    page = find_candidates(["https://www.sterling.ng/a"], RELAY, set())[0]
    assert page.csv_line("Sterling, Google Program").split(",")[1] == "Sterling  Google Program"


def test_article_links_come_from_the_body_only():
    html = """<html><body><nav><a href="https://menu.example/">Menu</a></nav>
    <div class="entry-content"><p><a href="/relative">Relatif</a>
    <a href="https://www.sterling.ng/apply">Apply</a></p></div></body></html>"""
    links = article_links(html, RELAY, ".entry-content, article, body")
    assert links == ["https://www.opportunitiesforafricans.com/relative",
                     "https://www.sterling.ng/apply"]


def opp() -> Opportunity:
    return Opportunity(id="sterling" + "0" * 8, titre="Sterling Bank-Google Certification",
                       url=RELAY, famille="Sites relais")


def test_candidates_counted_announced_once_and_hidden_once_added():
    ctx = RunContext({}, Rules.load(), set(), NOW)
    with Storage(":memory:") as db:
        discover(db, opp(), LINKS, set(), ctx)
        discover(db, opp(), ["https://www.sterling.ng/other"], set(), ctx)
        cands = {c["domaine"]: c for c in db.list_candidates()}
        assert cands["sterling.ng"]["mentions"] == 2
        d = digest_collect(db, NOW)
        assert d.candidates[0]["domaine"] == "sterling.ng"
        text = "\n".join(format_digest(d, NOW))
        assert "Sources à ajouter ?" in text and "sterling-ng,Sterling Bank" in text
        db.mark_candidates_announced([c["domaine"] for c in d.candidates], NOW.isoformat())
        assert digest_collect(db, NOW).candidates == []  # une seule fois dans le résumé
        # Ajoutée au registre : elle disparaît du tableau de bord.
        assert "sterling.ng" in {c["domaine"] for c in dashboard(db, NOW)["candidates"]}
        db.sync_sources([make_source(id="sterling", url="https://www.sterling.ng/careers")])
        assert "sterling.ng" not in {c["domaine"] for c in dashboard(db, NOW)["candidates"]}


def test_discovery_can_be_disabled():
    ctx = RunContext({"discovery": {"enabled": False}}, Rules.load(), set(), NOW)
    with Storage(":memory:") as db:
        assert discover(db, opp(), LINKS, set(), ctx) == 0
        assert db.list_candidates() == []


def test_telegram_channel_links_become_telegram_candidates():
    from crawler.discover import find_candidates, known_ats, telegram_candidate

    links = ["https://t.me/bourses_afrique", "https://t.me/share/url?url=x",
             "https://t.me/MonBot", "https://t.me/haminhappy"]
    known = known_ats(["https://t.me/s/haminhappy"])
    found = find_candidates(links, "https://relais.example/post", known)
    assert [c.domaine for c in found] == ["telegram:bourses_afrique"]
    cand = found[0]
    assert cand.methode == "telegram" and cand.url_source == "https://t.me/s/bourses_afrique"
    assert ",telegram,C,360," in cand.csv_line("Titre")
    assert telegram_candidate("https://example.org/canal") is None
