"""Lecture de l'annonce complète des fiches relais : pages simulées, jamais Internet."""

from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from crawler.article import READ_KEY, read_articles, reread
from crawler.classify import Rules
from crawler.models import Opportunity
from crawler.pipeline import RunContext
from crawler.storage import Storage
from tests.conftest import FakeClock, make_client

NOW = datetime(2026, 12, 2, 11, 0, tzinfo=UTC)
POST = (Path(__file__).parent / "fixtures/articles/relay-post.html").read_text(encoding="utf-8")
URL = "https://www.opportunitiesforafricans.com/sterling-google/"
SETTINGS = {"alerts": {"relay_families": ["Sites relais"]}, "articles": {"max_per_run": 5}}


def relay_opp(**kw) -> Opportunity:
    """La fiche telle que le flux RSS la donne : titre et date, rien d'autre."""
    base = dict(id="sterling" + "0" * 8, famille="Sites relais", source_id="ofa",
                titre="The Sterling Bank-Google Career Certification Program (Fully Funded)",
                extrait="The Sterling Bank-Google Career Certification Program\n"
                        "Mon, 16 Nov 2026 08:20:00 +0000",
                url=URL, type="Certification", domaines=["cyber", "ia"], score=80)
    base.update(kw)
    return Opportunity.model_validate(base)


class Site:
    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.paths: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
        return httpx.Response(self.status, text=POST)


async def run_reader(db: Storage, site: Site, settings=SETTINGS) -> int:
    ctx = RunContext(settings, Rules.load(), set(), NOW)
    async with make_client(site.handler, FakeClock()) as client:
        return await read_articles(db, client, ctx)


def test_reread_uses_the_full_announcement():
    article = "Eligibility: Nigerian women aged 18 to 35.\nDelivered online, in English, " \
              "for the people of the country. Application deadline: 15 December 2026."
    out = reread(relay_opp(resume="Résumé fait sur le titre seul."), article, Rules.load())
    assert out.eligibilite.exclus == ["Réservé aux ressortissants : Nigeria"]
    assert out.date_limite == date(2026, 12, 15) and out.langue == "en"
    assert out.resume == ""  # l'IA le refera à partir de l'annonce
    assert out.extrait.startswith("The Sterling Bank") and "Eligibility" in out.extrait


async def test_relay_fiche_read_once_and_rescored():
    site = Site()
    with Storage(":memory:") as db:
        db.save_opportunity(relay_opp())
        assert await run_reader(db, site) == 1
        opp = db.get_opportunity(relay_opp().id)
        assert opp.eligibilite.exclus == ["Réservé aux ressortissants : Nigeria"]
        assert opp.date_limite == date(2026, 12, 15) and opp.langue == "en"
        # Seul le corps de l'article compte : pas le menu ni les articles liés.
        assert "Kenya" not in " ".join(opp.eligibilite.exclus)
        assert opp.score < 80 and db.get_state(READ_KEY.format(opp.id))
        # Déjà lue : pas de nouvelle requête.
        assert await run_reader(db, site) == 0
    assert site.paths.count("/sterling-google/") == 1


async def test_only_relay_fiches_are_read_and_failures_are_not_retried():
    site = Site(status=404)
    with Storage(":memory:") as db:
        db.save_opportunity(relay_opp(id="official" + "0" * 8, famille="Universités et bourses"))
        db.save_opportunity(relay_opp(id="expired" + "0" * 9,
                                      drapeaux=["périmée : date limite passée"]))
        db.save_opportunity(relay_opp())
        assert await run_reader(db, site) == 0
        assert db.get_state(READ_KEY.format(relay_opp().id)).startswith("échec")
        assert db.get_opportunity(relay_opp().id).eligibilite.exclus == []
        await run_reader(db, site)
    # Une seule requête en tout : ni la fiche officielle, ni la périmée, ni un nouvel essai.
    assert [p for p in site.paths if p != "/robots.txt"] == ["/sterling-google/"]


async def test_disabled_and_budget():
    site = Site()
    with Storage(":memory:") as db:
        for i in range(3):
            db.save_opportunity(relay_opp(id=f"opp{i}" + "0" * 12, score=50 + i))
        assert await run_reader(db, site, {**SETTINGS, "articles": {"enabled": False}}) == 0
        assert await run_reader(db, site, {**SETTINGS, "articles": {"max_per_run": 2}}) == 2
        # Les mieux notées d'abord.
        assert db.get_state(READ_KEY.format("opp2" + "0" * 12))
        assert db.get_state(READ_KEY.format("opp0" + "0" * 12)) is None


async def test_already_read_fiches_are_fetched_once_more_for_their_links_only():
    """Fiches lues avant la découverte (F12) : une requête de plus, sans relecture."""
    site = Site()
    with Storage(":memory:") as db:
        db.save_opportunity(relay_opp(resume="Résumé déjà fait."))
        db.set_state(READ_KEY.format(relay_opp().id), "2026-12-02T10:00:00+00:00")
        assert await run_reader(db, site) == 0
        assert db.get_opportunity(relay_opp().id).resume == "Résumé déjà fait."
        await run_reader(db, site)
    assert site.paths.count("/sterling-google/") == 1
