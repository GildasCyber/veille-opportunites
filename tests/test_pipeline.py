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


async def test_method_without_collector_waits_quietly():
    site, tg = FakeSite(page("x")), Telegram()
    with Storage(":memory:") as db:
        db.sync_sources([make_source(methode="mail")])
        r = await run_once(db, site, tg, datetime.now(UTC))
        assert r.checked == 0 and r.errors == []
        # Vérifiée à la main (--source), elle donne un message clair au lieu de planter.
        r = await run_once(db, site, tg, datetime.now(UTC), only=["ex"])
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
        db.sync_sources([make_source(frequence_min=15, mots_declencheurs="applications open")])
        async with make_client(site.handler) as client:
            notifier = TelegramNotifier("1:fake", "42", transport=httpx.MockTransport(tg_down))
            await run(db, SETTINGS, client, notifier, ["B"], now_fn=lambda: now)
            before = db.get_snapshot("ex").contenu_normalise
            site.body = page("Applications open")
            r = await run(db, SETTINGS, client, notifier, ["B"],
                          now_fn=lambda: now + timedelta(minutes=15))
        assert r.alerts == 0 and r.errors
        assert db.get_snapshot("ex").contenu_normalise == before  # le changement sera réessayé
        assert db.count("alerts") == 0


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
            jobs["jobs"].append({"title": "Cybersecurity Fellow", "absolute_url": "u2",
                                 "location": {"name": "Remote"}})
            jobs["jobs"].append({"title": "Comptable", "absolute_url": "u3",
                                 "location": {"name": "Paris"}})
            r = await run(db, SETTINGS, client, tg.notifier(), ["B"],
                          now_fn=lambda: now + timedelta(minutes=15))
    assert r.alerts == 1
    assert "Cybersecurity Fellow" in tg.messages[0] and "Comptable" not in tg.messages[0]


# --- v1 : fiches, niveaux d'alerte, une seule alerte par opportunité -------------------

class JobsApi:
    """Fausse API Greenhouse dont on peut changer la liste d'offres."""

    def __init__(self) -> None:
        self.jobs: list[dict] = []

    def add(self, title: str, url: str, location: str = "Remote") -> None:
        self.jobs.append({"title": title, "absolute_url": url, "location": {"name": location}})

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, json={"jobs": self.jobs})


def api_source(**kw):
    base = dict(methode="api", url="https://boards-api.greenhouse.io/v1/boards/x/jobs",
                frequence_min=15, famille="Labos d'IA", types="Emploi; Stage")
    base.update(kw)
    return make_source(**base)


async def test_same_offer_seen_again_is_alerted_only_once():
    api, tg = JobsApi(), Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([api_source()])
        async with make_client(api.handler) as client:
            await run(db, SETTINGS, client, tg.notifier(), ["B"], now_fn=lambda: now)
            api.add("Security Engineer (AI safety)", "https://ex.org/j/1")
            r = await run(db, SETTINGS, client, tg.notifier(), ["B"],
                          now_fn=lambda: now + timedelta(minutes=15))
            assert (r.opportunities, r.alerts) == (1, 1)
            # L'offre disparaît puis revient : même fiche, pas de seconde alerte.
            api.jobs.clear()
            await run(db, SETTINGS, client, tg.notifier(), ["B"],
                      now_fn=lambda: now + timedelta(minutes=30))
            api.add("Security Engineer (AI safety)", "https://ex.org/j/1?utm_source=x")
            r = await run(db, SETTINGS, client, tg.notifier(), ["B"],
                          now_fn=lambda: now + timedelta(minutes=45))
        assert r.changes == 1 and r.alerts == 0
        assert len(tg.messages) == 1
        opp = db.list_opportunities()[0]
        assert opp.statut == "alerté" and opp.score >= 70
        assert opp.domaines == ["cyber", "ia"]


async def test_low_score_goes_to_digest_without_message():
    site, tg = FakeSite(page("Rien")), Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([make_source(frequence_min=15)])
        await run_once(db, site, tg, now)
        site.body = page("Nouvelle annonce : poste de comptable")
        r = await run_once(db, site, tg, now + timedelta(minutes=15))
        assert (r.opportunities, r.alerts, r.digest) == (1, 0, 1)
        assert tg.messages == []
        assert db.list_opportunities()[0].statut == "nouveau"


async def test_test_page_alerts_on_every_change():
    site, tg = FakeSite(page("Candidatures fermées")), Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    settings = SETTINGS | {"alerts": {"always_immediate": ["test-page"]}}
    with Storage(":memory:") as db:
        db.sync_sources([make_source(id="test-page", mots_declencheurs="ouvertes",
                                     frequence_min=15)])
        async with make_client(site.handler) as client:
            for i, status in enumerate(["Candidatures ouvertes", "Candidatures fermées",
                                        "Candidatures ouvertes"]):
                at = now + timedelta(minutes=15 * i)
                await run(db, settings, client, tg.notifier(), ["B"], now_fn=lambda at=at: at)
                site.body = page(status)
            await run(db, settings, client, tg.notifier(), ["B"],
                      now_fn=lambda: now + timedelta(minutes=60))
        assert len(tg.messages) == 3


async def test_relay_never_alerts_but_official_source_does_once():
    tg = Telegram()
    relay_api, official_api = JobsApi(), JobsApi()

    def handler(request):
        api = relay_api if "relay" in request.url.path else official_api
        return api.handler(request)

    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([
            api_source(id="relais", famille="Sites relais", types="Toutes",
                       url="https://boards-api.greenhouse.io/v1/boards/relay/jobs"),
            api_source(id="officiel", url="https://boards-api.greenhouse.io/v1/boards/x/jobs",
                       organisation="Anthropic"),
        ])
        async with make_client(handler) as client:
            await run(db, SETTINGS, client, tg.notifier(), ["B"], now_fn=lambda: now)
            relay_api.add("Anthropic AI Security Fellowship 2027", "https://relay.org/p/1")
            r = await run(db, SETTINGS, client, tg.notifier(), ["B"],
                          now_fn=lambda: now + timedelta(minutes=15))
            assert r.alerts == 0
            official_api.add("Anthropic AI Security Fellowship 2027", "https://ex.org/j/9")
            r = await run(db, SETTINGS, client, tg.notifier(), ["B"],
                          now_fn=lambda: now + timedelta(minutes=30))
        assert r.alerts == 1 and db.count("opportunities") == 1
        opp = db.list_opportunities()[0]
        assert opp.premiere_source == "relais" and opp.url == "https://ex.org/j/9"


async def test_scam_is_saved_with_reason_but_never_alerted():
    api, tg = JobsApi(), Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([api_source()])
        async with make_client(api.handler) as client:
            await run(db, SETTINGS, client, tg.notifier(), ["B"], now_fn=lambda: now)
            api.add("Cyber security job, visa garanti", "https://ex.org/j/2")
            r = await run(db, SETTINGS, client, tg.notifier(), ["B"],
                          now_fn=lambda: now + timedelta(minutes=15))
        assert (r.alerts, r.excluded) == (0, 1)
        assert db.list_opportunities()[0].drapeaux[0].startswith("arnaque")


def test_relay_with_high_score_goes_to_digest_not_immediate():
    """Les relais (OD, OFA…) arrivent au résumé du matin, jamais en alerte immédiate."""
    from crawler.classify import Rules
    from crawler.detect import Change
    from crawler.models import Opportunity
    from crawler.pipeline import RunContext, decide_level

    ctx = RunContext({"alerts": {"silent_families": ["Outils de découverte"],
                                 "digest_only_families": ["Sites relais"]}},
                     Rules.load(), set(), datetime(2026, 12, 2, tzinfo=UTC))
    opp = Opportunity(id="r", titre="Bourse cyber", url="https://ex.org/b", score=90)
    change = Change(first_seen=False, changed=True, added=["Bourse cyber"])
    assert decide_level(opp, make_source(famille="Sites relais"), change, ctx) == "resume"
    assert decide_level(opp, make_source(famille="Outils de découverte"), change, ctx) == "archive"
    assert decide_level(opp, make_source(famille="Bourses"), change, ctx) == "immediat"


async def test_ai_summary_on_new_fiche_only():
    """L'IA n'est appelée que sur une fiche née d'un changement, et son résumé est gardé."""
    import json

    from crawler.extract_ai import AIEnricher

    calls: list[str] = []

    def ai_handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        answer = {"resume": "Bootcamp gratuit en cybersécurité, ouvert à l'Afrique.",
                  "regions": ["Afrique"]}
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": json.dumps(answer)}]}}]})

    def enricher() -> AIEnricher:
        return AIEnricher({}, {"Formation / bootcamp"}, env={"GEMINI_API_KEY": "k"},
                          transport=httpx.MockTransport(ai_handler))

    site, tg = FakeSite(page("Applications closed")), Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([make_source(id="ex", mots_declencheurs="applications open")])
        await run_once(db, site, tg, now, ai=enricher())
        # Première capture : une seule fiche (l'inventaire de la page), résumée par l'IA.
        assert len(calls) == 1 and tg.messages == []
        site.body = page("Applications open")
        await run_once(db, site, tg, now + timedelta(minutes=40), ai=enricher())
        assert len(calls) == 2  # l'inventaire n'est pas refait
        fiche = next(o for o in db.list_opportunities() if o.origine != "inventaire")
        assert fiche.resume.startswith("Bootcamp gratuit")
        assert "📝 Bootcamp gratuit" in tg.messages[-1]



async def test_harvest_lists_offers_already_online_without_alert():
    """Au premier passage, les offres déjà présentes deviennent des fiches, sans alerte."""
    site, tg = FakeSite(page("Bourse ouverte jusqu'au 15 janvier 2027")), Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([make_source(id="ex", organisation="Université X")])
        r = await run_once(db, site, tg, now)
        assert r.harvested == 1 and r.alerts == 0 and tg.messages == []
        fiche = db.list_opportunities()[0]
        assert fiche.origine == "inventaire" and fiche.titre == "Université X"
        assert fiche.date_limite is not None
        # Une seule fois par source.
        r2 = await run_once(db, site, tg, now + timedelta(minutes=40))
        assert r2.harvested == 0 and len(db.list_opportunities()) == 1


async def test_harvest_can_be_disabled_and_skips_test_page():
    site, tg = FakeSite(page("x")), Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    off = {**SETTINGS, "harvest": {"enabled": False}}
    with Storage(":memory:") as db:
        db.sync_sources([make_source(id="ex")])
        clock = FakeClock()
        async with make_client(site.handler, clock) as client:
            r = await run(db, off, client, tg.notifier(), ["B"], now_fn=lambda: now)
        assert r.harvested == 0
    test_page = {**SETTINGS, "alerts": {**SETTINGS["alerts"], "always_immediate": ["test-page"]}}
    with Storage(":memory:") as db:
        db.sync_sources([make_source(id="test-page")])
        async with make_client(site.handler, FakeClock()) as client:
            r = await run(db, test_page, client, tg.notifier(), ["B"], now_fn=lambda: now)
        assert r.harvested == 0  # la page de test n'est pas une offre


async def test_ai_budget_left_summarizes_backlog():
    """Le budget IA restant résume les fiches d'inventaire qui n'ont pas de résumé."""
    import json

    from crawler.extract_ai import AIEnricher

    def ai_handler(request: httpx.Request) -> httpx.Response:
        answer = {"resume": "Résumé tardif."}
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": json.dumps(answer)}]}}]})

    site, tg = FakeSite(page("Bourse ouverte")), Telegram()
    now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    with Storage(":memory:") as db:
        db.sync_sources([make_source(id="ex")])
        await run_once(db, site, tg, now)  # sans IA : fiche d'inventaire sans résumé
        assert db.list_opportunities()[0].resume == ""
        ai = AIEnricher({}, {"Bourse d'études"}, env={"GEMINI_API_KEY": "k"},
                        transport=httpx.MockTransport(ai_handler))
        await run_once(db, site, tg, now + timedelta(minutes=40), ai=ai)
        assert db.list_opportunities()[0].resume == "Résumé tardif."


def test_new_summary_prompt_redoes_old_summaries_once():
    from crawler.models import Opportunity
    from crawler.pipeline import SUMMARY_VERSION_KEY, refresh_summary_version

    with Storage(":memory:") as db:
        db.sync_sources([make_source(id="ex")])
        db.save_opportunity(Opportunity(id="o1", titre="Bourse", organisation="X",
                                        url="https://x.test/b", source_id="ex",
                                        premiere_detection="2026-12-01T08:00:00+00:00",
                                        premiere_source="ex", vu_le="2026-12-01T08:00:00+00:00",
                                        resume="Ancien résumé trop court."))
        assert refresh_summary_version(db) == 1
        assert db.list_opportunities()[0].resume == ""
        assert db.get_state(SUMMARY_VERSION_KEY)
        db.save_opportunity(db.list_opportunities()[0].model_copy(update={"resume": "Nouveau."}))
        assert refresh_summary_version(db) == 0  # une seule fois
        assert db.list_opportunities()[0].resume == "Nouveau."
