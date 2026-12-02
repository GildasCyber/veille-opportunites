"""Tests de l'extraction par IA (F6) : fournisseurs simulés, jamais Internet."""

import json
from datetime import date

import httpx

from crawler.extract_ai import AIEnricher, AIFields, merge, parse_json
from crawler.models import Eligibility, Opportunity
from crawler.notify.telegram import format_opportunity

TYPES = {"Bourse d'études", "Emploi", "Formation / bootcamp"}
ANSWER = {
    "resume": "Master en cybersécurité financé par l'UE. Ouvert aux Africains titulaires "
              "d'une licence. Candidature en ligne avant le 15 janvier 2027.",
    "type": "Bourse d'études", "date_limite": "2027-01-15", "ouverture": None,
    "debut": "2027-09-01", "cout": "gratuit", "regions": ["Afrique"], "exclus": [],
    "a_distance": False, "diplome": "Licence", "age_max": None,
}


def opp(**kw) -> Opportunity:
    base = dict(id="abc123" + "0" * 10, titre="CYBERSURE master", organisation="Erasmus",
                url="https://ex.org/m", extrait="Applications open until 15 January 2027.")
    base.update(kw)
    return Opportunity.model_validate(base)


def gemini_reply(payload: dict) -> dict:
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}


def openai_reply(payload: dict) -> dict:
    return {"choices": [{"message": {"content": "```json\n" + json.dumps(payload) + "\n```"}}]}


class FakeAI:
    """Faux fournisseurs : statut par hôte, et requêtes reçues."""

    def __init__(self, status: dict[str, int] | None = None) -> None:
        self.status = status or {}
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        code = self.status.get(host, 200)
        if code != 200:
            return httpx.Response(code, json={"error": "quota"})
        if "googleapis" in host:
            return httpx.Response(200, json=gemini_reply(ANSWER))
        return httpx.Response(200, json=openai_reply(ANSWER))

    def enricher(self, env: dict[str, str], **cfg) -> AIEnricher:
        return AIEnricher(cfg, TYPES, env=env, transport=httpx.MockTransport(self.handler))


ALL_KEYS = {"GEMINI_API_KEY": "g-key", "GROQ_API_KEY": "q-key", "NVIDIA_API_KEY": "nvapi-k"}


async def test_gemini_first_key_in_header_not_url():
    fake = FakeAI()
    out = await fake.enricher(ALL_KEYS).enrich(opp())
    assert out.resume.startswith("Master en cybersécurité")
    req = fake.requests[0]
    assert req.url.host == "generativelanguage.googleapis.com"
    assert req.headers["x-goog-api-key"] == "g-key" and "g-key" not in str(req.url)
    assert len(fake.requests) == 1


async def test_falls_back_to_groq_then_nvidia():
    fake = FakeAI({"generativelanguage.googleapis.com": 429, "api.groq.com": 500})
    ai = fake.enricher(ALL_KEYS)
    out = await ai.enrich(opp())
    hosts = [r.url.host for r in fake.requests]
    assert hosts == ["generativelanguage.googleapis.com", "api.groq.com",
                     "integrate.api.nvidia.com"]
    assert fake.requests[-1].headers["authorization"] == "Bearer nvapi-k"
    assert out.resume and ai.stats == {"nvidia": 1}
    # Quota atteint : Gemini et Groq ne sont plus essayés pendant ce run.
    await ai.enrich(opp(id="def456" + "0" * 10))
    assert [r.url.host for r in fake.requests[3:]] == ["integrate.api.nvidia.com"]


async def test_retired_models_trigger_discovery_once():
    """Modèles configurés retirés (404) : on demande la liste au fournisseur, une fois."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(f"{request.method} {path}")
        if request.method == "GET":
            return httpx.Response(200, json={"models": [
                {"name": "models/gemini-9-pro", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-9-flash-lite-preview",
                 "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-9-flash-lite",
                 "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/text-embedding-9", "supportedGenerationMethods": ["embedContent"]},
            ]})
        if "gemini-9-flash-lite:" in path:
            return httpx.Response(200, json=gemini_reply(ANSWER))
        return httpx.Response(404, json={"error": "not found"})

    ai = AIEnricher({"gemini_models": ["gemini-2.5-flash-lite"]}, TYPES,
                    env={"GEMINI_API_KEY": "g"}, transport=httpx.MockTransport(handler))
    assert (await ai.enrich(opp())).resume
    assert calls == ["POST /v1beta/models/gemini-2.5-flash-lite:generateContent",
                     "GET /v1beta/models",
                     "POST /v1beta/models/gemini-9-flash-lite:generateContent"]
    # Fiche suivante : directement le bon modèle, sans nouvelle découverte.
    await ai.enrich(opp(id="other"))
    assert calls[-1] == "POST /v1beta/models/gemini-9-flash-lite:generateContent"
    assert len(calls) == 4


async def test_no_model_at_all_disables_provider_for_the_run():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"models": []})
        return httpx.Response(404)

    ai = AIEnricher({"gemini_models": ["old"]}, TYPES, env={"GEMINI_API_KEY": "g"},
                    transport=httpx.MockTransport(handler))
    await ai.enrich(opp())
    await ai.enrich(opp(id="other"))
    assert calls == ["POST", "GET"] and "gemini" in ai.dead


async def test_without_keys_nothing_is_called():
    fake = FakeAI()
    ai = fake.enricher({})
    assert not ai.active
    assert await ai.enrich(opp()) == opp()
    assert fake.requests == []


async def test_all_providers_down_keeps_rules_result():
    fake = FakeAI({"generativelanguage.googleapis.com": 503, "api.groq.com": 401,
                   "integrate.api.nvidia.com": 429})
    original = opp()
    assert await fake.enricher(ALL_KEYS).enrich(original) == original


async def test_budget_per_run_and_existing_summary_skipped():
    fake = FakeAI()
    ai = fake.enricher(ALL_KEYS, max_calls_per_run=1)
    await ai.enrich(opp())
    await ai.enrich(opp(id="zzz"))
    assert len(fake.requests) == 1
    already = opp(resume="Déjà résumée.")
    assert await fake.enricher(ALL_KEYS).enrich(already) == already


async def test_invalid_json_goes_to_next_provider():
    def handler(request: httpx.Request) -> httpx.Response:
        if "googleapis" in request.url.host:
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [
                {"text": "Désolé, je ne peux pas."}]}}]})
        return httpx.Response(200, json=openai_reply(ANSWER))

    ai = AIEnricher({}, TYPES, env=ALL_KEYS, transport=httpx.MockTransport(handler))
    assert (await ai.enrich(opp())).resume
    assert ai.stats == {"groq": 1}


def test_merge_only_fills_empty_fields():
    rules = opp(type="Emploi", date_limite=date(2027, 1, 10), cout="payant",
                eligibilite=Eligibility(regions=["Monde"]))
    out = merge(rules, AIFields.model_validate(ANSWER), TYPES)
    assert out.type == "Emploi" and out.date_limite == date(2027, 1, 10)
    assert out.cout == "payant" and out.eligibilite.regions == ["Monde"]
    assert out.debut == date(2027, 9, 1) and out.eligibilite.diplome == "Licence"
    assert out.resume


def test_merge_ignores_unknown_type_and_bad_values():
    ai = AIFields.model_validate({**ANSWER, "type": "Truc inventé", "date_limite": "",
                                  "regions": "Afrique"})
    out = merge(opp(), ai, TYPES)
    assert out.type == "" and out.date_limite is None
    assert out.eligibilite.regions == ["Afrique"]


def test_parse_json_with_code_fence():
    assert parse_json('```json\n{"resume": "ok"}\n```') == {"resume": "ok"}


def test_telegram_alert_shows_summary_instead_of_raw_excerpt():
    text = format_opportunity(opp(resume="Résumé <court> en français."))
    assert "📝 Résumé &lt;court&gt; en français." in text
    assert "Applications open" not in text
