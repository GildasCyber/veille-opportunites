"""Tests de bout en bout : faux site + fausse API Telegram, sans réseau."""

from datetime import UTC, datetime, timedelta

import httpx

from crawler.notify.telegram import TelegramNotifier
from crawler.pipeline import run
from crawler.storage import Storage
from tests.conftest import FakeClock, make_client, make_source

SETTINGS = {"run": {"priorities": ["v0"], "time_budget_s": 30},
            "alerts": {"silent_families": ["Sites relais"]}}


class FakeSite:
    def __init__(self, body: str) -> None:
        self.body = body
        self.status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(self.status, text=self.body)


def page(status: str) -> str:
    return f"<html><body><main><h1>Bootcamp</h1><p id='s'>{status}</p></main></body></html>"


class Telegram:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def notifier(self) -> TelegramNotifier:
        def handler(request: httpx.Request) -> httpx.Response:
            self.messages.append(request.content.decode())
            return httpx.Response(200, json={"ok": True})
        return TelegramNotifier("1:fake", "42", transport=httpx.MockTransport(handler))


async def run_once(db, site, tg, now, **kw):
    clock = FakeClock()
    async with make_client(site.handler, clock) as client:
        return await run(db, SETTINGS, client, tg.notifier(), ["B"], now_fn=lambda: now, **kw)


async def test_change_on_page_sends_one_alert_then_nothing():
    site, tg = FakeSite(page("Applications closed")), Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([make_source(id="test-page", mots_declencheurs="applications open",
                                     frequence_min=15)])
        r1 = await run_once(db, site, tg, now)
        assert (r1.baselines, r1.alerts) == (1, 0)  # première capture : pas d'alerte

        site.body = page("Applications open")
        r2 = await run_once(db, site, tg, now + timedelta(minutes=15))
        assert r2.alerts == 1
        assert "Ouverture probable" in tg.messages[0]
        assert db.count("alerts") == 1

        r3 = await run_once(db, site, tg, now + timedelta(minutes=30))
        assert (r3.changes, r3.alerts) == (0, 0)  # page identique : rien
        assert len(tg.messages) == 1


async def test_source_not_due_is_skipped():
    site, tg = FakeSite(page("x")), Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([make_source(frequence_min=60)])
        await run_once(db, site, tg, now)
        r = await run_once(db, site, tg, now + timedelta(minutes=15))
        assert r.checked == 0


async def test_error_counts_failures_and_does_not_stop_others():
    tg = Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.host == "broken.org":
            return httpx.Response(404)
        return httpx.Response(200, text=page("ok"))

    with Storage(":memory:") as db:
        db.sync_sources([make_source(id="broken", url="https://broken.org/"),
                         make_source(id="good", url="https://good.org/")])
        async with make_client(handler) as client:
            r = await run(db, SETTINGS, client, tg.notifier(), ["B"], now_fn=lambda: now)
        assert r.checked == 2 and len(r.errors) == 1
        assert db.get_snapshot("broken").echecs_consecutifs == 1
        assert db.get_snapshot("good").statut == "ok"


async def test_unsupported_method_is_an_error_not_a_crash():
    site, tg = FakeSite(page("x")), Telegram()
    with Storage(":memory:") as db:
        db.sync_sources([make_source(methode="navigateur")])
        r = await run_once(db, site, tg, datetime.now(UTC))
        assert "aucun collecteur" in r.errors[0]


async def test_silent_family_never_alerts():
    site, tg = FakeSite(page("v1")), Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([make_source(famille="Sites relais", frequence_min=15)])
        await run_once(db, site, tg, now)
        site.body = page("v2")
        r = await run_once(db, site, tg, now + timedelta(minutes=15))
        assert r.changes == 1 and r.alerts == 0


async def test_failed_telegram_keeps_old_capture_for_retry():
    site = FakeSite(page("v1"))
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)

    def tg_down(request):
        return httpx.Response(400, json={"description": "chat not found"})

    with Storage(":memory:") as db:
        db.sync_sources([make_source(frequence_min=15)])
        async with make_client(site.handler) as client:
            notifier = TelegramNotifier("1:fake", "42", transport=httpx.MockTransport(tg_down))
            await run(db, SETTINGS, client, notifier, ["B"], now_fn=lambda: now)
            before = db.get_snapshot("ex").contenu_normalise
            site.body = page("v2")
            r = await run(db, SETTINGS, client, notifier, ["B"],
                          now_fn=lambda: now + timedelta(minutes=15))
        assert r.alerts == 0 and r.errors
        assert db.get_snapshot("ex").contenu_normalise == before  # le changement sera réessayé


async def test_api_items_filtered_by_trigger_words():
    tg = Telegram()
    jobs = {"jobs": [{"title": "Chef", "absolute_url": "u1", "location": {"name": "Paris"}}]}

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, json=jobs)

    src = make_source(methode="api", url="https://boards-api.greenhouse.io/v1/boards/x/jobs",
                      mots_declencheurs="remote; fellow", frequence_min=15)
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([src])
        async with make_client(handler) as client:
            await run(db, SETTINGS, client, tg.notifier(), ["B"], now_fn=lambda: now)
            jobs["jobs"].append({"title": "Security Fellow", "absolute_url": "u2",
                                 "location": {"name": "Remote"}})
            jobs["jobs"].append({"title": "Comptable", "absolute_url": "u3",
                                 "location": {"name": "Paris"}})
            r = await run(db, SETTINGS, client, tg.notifier(), ["B"],
                          now_fn=lambda: now + timedelta(minutes=15))
    assert r.alerts == 1
    assert "Security Fellow" in tg.messages[0] and "Comptable" not in tg.messages[0]
