"""Tests du collecteur `motcle` (recherche par mots-clés) et de son roulement."""

from datetime import UTC, datetime, timedelta

import httpx

from crawler.collectors.keyword import (
    alerts_feeds,
    collect_keyword,
    google_news_url,
    keyword_sources,
    wordpress_url,
)
from crawler.http import FetchError
from crawler.models import Keyword
from crawler.notify.telegram import TelegramNotifier
from crawler.pipeline import run
from crawler.scheduler import rotate
from crawler.storage import Storage
from tests.conftest import fixture_text, make_client

SETTINGS = {"keywords": {"wordpress_sites": ["www.opportunitydesk.org"], "max_per_run": 2},
            "alerts": {"silent_families": ["Sites relais"],
                       "digest_only_families": ["Recherche par mots-clés"]},
            "run": {"priorities": ["v0"], "time_budget_s": 30}}


def kw(id: str, moteur: str = "google_news_rss", **extra) -> Keyword:
    base = dict(id=id, requete="bourse cybersécurité", langue="fr", type="Bourse d'études",
                domaine="cyber", moteur=moteur, actif="oui")
    base.update(extra)
    return Keyword.model_validate(base)


def test_gdelt_url():
    from crawler.collectors.keyword import gdelt_url

    url = gdelt_url("bourse cybersécurité", "fr", 7)
    assert url.startswith("https://api.gdeltproject.org/api/v2/doc/doc?query=bourse+cybers")
    assert "sourcelang%3Afrench" in url and "format=rss" in url and "timespan=7d" in url
    src = keyword_sources([kw("k1", "gdelt")], SETTINGS)[0]
    assert src.id == "kw-k1" and src.url.startswith("https://api.gdeltproject.org/")


def test_urls():
    url = google_news_url("bourse cybersécurité", "fr", 7)
    assert url.startswith("https://news.google.com/rss/search?q=bourse+cybers")
    assert "when%3A7d" in url and url.endswith("hl=fr&gl=BF&ceid=BF:fr")
    assert google_news_url("x", "en", 7).endswith("ceid=US:en")
    assert wordpress_url("opportunitydesk.org/", "cloud") == \
        "https://opportunitydesk.org/?s=cloud&feed=rss2"


def test_keyword_sources():
    env = {"GOOGLE_ALERTS_FEEDS": "k19=https://www.google.com/alerts/feeds/1/2"}
    srcs = keyword_sources([kw("k01"), kw("k02", actif="non"), kw("k20", "wordpress_search"),
                            kw("k19", "google_alerts"), kw("k30", "google_alerts")],
                           SETTINGS, env)
    by_id = {s.id: s for s in srcs}
    assert set(by_id) == {"kw-k01", "kw-k20-opportunitydesk", "kw-k19"}
    assert by_id["kw-k01"].methode == "motcle" and by_id["kw-k01"].vitesse == "C"
    assert by_id["kw-k01"].famille == "Recherche par mots-clés"
    assert by_id["kw-k20-opportunitydesk"].famille == "Sites relais"
    # Le vrai flux Google Alerts (secret) n'est jamais dans la source.
    assert "feeds" not in by_id["kw-k19"].url


def test_alerts_feeds_parsing():
    assert alerts_feeds({"GOOGLE_ALERTS_FEEDS": "k1=https://a, k2=https://b\nbad=http://c"}) \
        == {"k1": "https://a", "k2": "https://b"}
    assert alerts_feeds({}) == {}


async def test_google_alerts_uses_secret_url(monkeypatch):
    monkeypatch.setenv("GOOGLE_ALERTS_FEEDS", "k19=https://www.google.com/alerts/feeds/1/2")
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=fixture_text("feed.xml"))

    src = keyword_sources([kw("k19", "google_alerts")], SETTINGS)[0]
    async with make_client(handler) as client:
        result = await collect_keyword(src, client)
    assert result.items and seen[-1] == "https://www.google.com/alerts/feeds/1/2"


def test_rotation_least_recent_first():
    srcs = keyword_sources([kw("k1"), kw("k2"), kw("k3")], SETTINGS)
    now = datetime(2026, 12, 1, tzinfo=UTC)
    last = {"kw-k1": now, "kw-k2": None, "kw-k3": now - timedelta(days=2)}
    assert [s.id for s in rotate(srcs, last, 2)] == ["kw-k2", "kw-k3"]


NEWS = '<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>' \
    '{items}</channel></rss>'
ITEM = "<item><title>{t}</title><link>{u}</link></item>"


async def test_keyword_results_go_to_digest_not_immediate():
    feed = {"items": ITEM.format(t="Ancien article", u="https://news.ex/1")}
    sent = []

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=NEWS.format(items=feed["items"]))

    def tg(request):
        sent.append(request.content)
        return httpx.Response(200, json={"ok": True})

    notifier = TelegramNotifier("1:x", "42", transport=httpx.MockTransport(tg))
    now = datetime(2026, 12, 1, 6, 31, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_keywords([kw("k01")])
        async with make_client(handler) as client:
            r = await run(db, SETTINGS, client, notifier, ["A", "C"], now_fn=lambda: now)
            assert r.baselines == 1
            feed["items"] += ITEM.format(
                t="Bourse entièrement financée en cybersécurité pour étudiants africains",
                u="https://news.ex/2")
            r = await run(db, SETTINGS, client, notifier, ["A", "C"],
                          now_fn=lambda: now + timedelta(days=1))
            # Pas de mots-clés avec les seules sources B.
            r_b = await run(db, SETTINGS, client, notifier, ["B"],
                            now_fn=lambda: now + timedelta(days=2))
        assert r.opportunities == 1 and r.alerts == 0 and r.digest == 1
        assert sent == [] and r_b.checked == 0
        # « Ancien article » était déjà là au premier passage : fiche d'inventaire.
        opp = next(o for o in db.list_opportunities() if o.origine != "inventaire")
        assert opp.score >= 70 and opp.type == "Bourse d'études"


async def test_gdelt_one_query_per_run_even_with_crawl():
    """GDELT (lent) : 1 requête par run, même pendant un crawl B ; WordPress seulement en C."""
    seen = []

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        seen.append(request.url.host)
        return httpx.Response(200, text=NEWS.format(items=""))

    settings = SETTINGS | {"keywords": {"wordpress_sites": ["wp.org"], "slow_per_run": 1}}
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_keywords([kw("k1", "gdelt"), kw("k2", "gdelt"), kw("k3", "wordpress_search")])
        async with make_client(handler) as client:
            notifier = TelegramNotifier(None, None)
            await run(db, settings, client, notifier, ["B"], now_fn=lambda: now)
            assert seen == ["api.gdeltproject.org"]
            await run(db, settings, client, notifier, ["A", "C"],
                      now_fn=lambda: now + timedelta(minutes=15))
        assert seen.count("api.gdeltproject.org") == 2 and "wp.org" in seen
        assert db.get_snapshot("kw-k1") and db.get_snapshot("kw-k2")


async def test_google_alerts_url_never_appears_in_errors(monkeypatch):
    """L'adresse du flux est secrète : une erreur ne montre que l'adresse de façade."""
    secret = "https://www.google.com/alerts/feeds/1234567/890"
    monkeypatch.setenv("GOOGLE_ALERTS_FEEDS", f"k19={secret}")

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(404)

    src = keyword_sources([kw("k19", "google_alerts")], SETTINGS)[0]
    async with make_client(handler) as client:
        try:
            await collect_keyword(src, client)
        except FetchError as exc:
            message = str(exc)
        else:
            raise AssertionError("une erreur était attendue")
    assert "1234567" not in message and "google.com/alerts" in message
