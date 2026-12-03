"""F6 (partie IA) — Résumé en français et champs manquants, par une IA gratuite.

Règles d'abord (`crawler/extract.py`) ; l'IA n'est appelée que sur une fiche nouvelle,
née d'un changement détecté, et seulement pour :
- écrire un résumé de 2 ou 3 phrases en français ;
- compléter les champs que les règles n'ont pas trouvés (jamais les remplacer).

Fournisseurs essayés dans l'ordre (section 7, N1 : offres gratuites sans carte) :
Gemini (Google AI Studio), puis Groq, puis NVIDIA (build.nvidia.com). Sans clé, en cas
de quota atteint ou de panne, la fiche reste celle des règles : le pipeline fonctionne
toujours sans IA.

Les clés viennent des secrets GEMINI_API_KEY, GROQ_API_KEY et NVIDIA_API_KEY, jamais du
dépôt ; elles passent dans un en-tête HTTP (pas dans l'URL) et sont masquées dans les
journaux.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Mapping
from datetime import date
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError, field_validator

from crawler.models import Cost, Opportunity

log = logging.getLogger(__name__)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_LIST_URL = "https://generativelanguage.googleapis.com/v1beta/models"
# Quand les modèles configurés ont disparu : morceaux de nom recherchés, par préférence.
PREFER = {
    "gemini": ["flash-lite", "flash"],
    "groq": ["gpt-oss-20b", "llama-3.1-8b", "gpt-oss", "llama"],
    "nvidia": ["llama-3.3-70b-instruct", "llama-3.1-8b-instruct", "instruct"],
}
RE_UNSUITABLE = re.compile(r"preview|exp|tts|image|audio|embed|vision|guard|whisper|live|"
                           r"thinking|robotics|computer-use", re.IGNORECASE)
# Fournisseurs au format « chat completions » d'OpenAI : même requête, autre adresse.
OPENAI_LIKE_URLS = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "nvidia": "https://integrate.api.nvidia.com/v1/chat/completions",
}

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "max_calls_per_run": 20,
    "timeout_s": 30,
    "max_input_chars": 4000,
    # Espacement entre deux appels : les offres gratuites limitent les requêtes/minute.
    "min_interval_s": 4,
    "providers": ["gemini", "groq", "nvidia"],
    # Plusieurs modèles par fournisseur : si l'un est retiré (404), on passe au suivant.
    "gemini_models": ["gemini-2.5-flash-lite", "gemini-2.5-flash"],
    "groq_models": ["openai/gpt-oss-20b", "llama-3.1-8b-instant"],
    "nvidia_models": ["meta/llama-3.3-70b-instruct", "meta/llama-3.1-8b-instruct"],
}
# Longueur maximale gardée d'un résumé (l'IA en vise 750).
# Version de la consigne de résumé : la changer fait refaire les résumés des fiches ouvertes.
SUMMARY_VERSION = "2"
SUMMARY_MAX = 900
ENV_KEYS = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "nvidia": "NVIDIA_API_KEY"}

PROMPT = """Tu aides un jeune diplômé en informatique (option sécurité), basé à Ouagadougou
(Burkina Faso), à repérer des opportunités : bourses, formations, certifications,
fellowships, compétitions, stages, emplois.

Lis l'annonce ci-dessous et réponds UNIQUEMENT par un objet JSON avec ces clés :
- "resume" : un paragraphe de 4 à 6 phrases simples en français, 750 caractères au plus.
  La 1re phrase dit clairement DE QUOI il s'agit : la nature (bourse de master, formation
  gratuite, stage, emploi, compétition…), le domaine (cybersécurité, IA, informatique…), le
  pays ou « en ligne », et l'organisme. Puis : qui peut candidater (nationalités, niveau
  d'études, âge, expérience) et si un Burkinabè semble admis ; ce qui est offert
  (financement, durée, avantages) ; la date limite ; comment candidater.
  Ne cite que ce qui est dans le texte : si une information manque, dis-le brièvement
  (ex. « Date limite non précisée »). N'invente rien.
- "type" : un seul choix parmi {types}, ou null.
- "date_limite", "ouverture", "debut" : dates au format AAAA-MM-JJ, ou null si absentes.
- "cout" : "gratuit", "partiel", "payant" ou "inconnu".
- "regions" : zones admises citées (ex. "Afrique", "Burkina Faso", "Monde"), sinon [].
- "exclus" : restrictions citées (ex. "citoyens UE uniquement"), sinon [].
- "a_distance" : true, false ou null.
- "diplome" : niveau exigé (ex. "Licence", "Master"), ou null.
- "age_max" : âge maximum en nombre, ou null.
Si une information n'est pas dans le texte, mets null : ne devine pas.

Titre : {titre}
Organisation : {organisation}
Lien : {url}
Texte :
{texte}
"""


class AIFields(BaseModel):
    """Réponse attendue de l'IA, validée avant usage (une réponse invalide est ignorée)."""

    resume: str = ""
    type: str | None = None
    date_limite: date | None = None
    ouverture: date | None = None
    debut: date | None = None
    cout: Cost | None = None
    regions: list[str] = []
    exclus: list[str] = []
    a_distance: bool | None = None
    diplome: str | None = None
    age_max: int | None = None

    @field_validator("resume")
    @classmethod
    def _short(cls, v: str) -> str:
        v = " ".join((v or "").split())
        return v if len(v) <= SUMMARY_MAX else v[: SUMMARY_MAX - 1].rsplit(" ", 1)[0] + "…"

    @field_validator("date_limite", "ouverture", "debut", "age_max", "cout", mode="before")
    @classmethod
    def _empty_is_none(cls, v: Any) -> Any:
        return None if v in ("", "null", "inconnu_date") else v

    @field_validator("regions", "exclus", mode="before")
    @classmethod
    def _as_list(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            return [v] if v.strip() else []
        return [str(x) for x in v if str(x).strip()][:6]


class ProviderError(Exception):
    """Un fournisseur n'a pas pu répondre (quota, panne, modèle retiré, JSON invalide)."""


def parse_json(text: str) -> dict[str, Any]:
    """Le premier objet JSON d'une réponse (certains modèles l'entourent de ```json)."""
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise ProviderError("réponse sans JSON")
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError as exc:
        raise ProviderError("JSON illisible") from exc
    if not isinstance(data, dict):
        raise ProviderError("JSON inattendu")
    return data


def merge(opp: Opportunity, ai: AIFields, allowed_types: set[str]) -> Opportunity:
    """Les règles gardent la main : l'IA ne fait que remplir les champs vides."""
    update: dict[str, Any] = {}
    if ai.resume:
        update["resume"] = ai.resume
    if not opp.type and ai.type in allowed_types:
        update["type"] = ai.type
    for field in ("date_limite", "ouverture", "debut"):
        if getattr(opp, field) is None and getattr(ai, field) is not None:
            update[field] = getattr(ai, field)
    if opp.cout == "inconnu" and ai.cout and ai.cout != "inconnu":
        update["cout"] = ai.cout
    e = opp.eligibilite
    elig: dict[str, Any] = {}
    if not e.regions and ai.regions:
        elig["regions"] = ai.regions
    if not e.exclus and ai.exclus:
        elig["exclus"] = ai.exclus
    if e.a_distance is None and ai.a_distance is not None:
        elig["a_distance"] = ai.a_distance
    if not e.diplome and ai.diplome:
        elig["diplome"] = ai.diplome
    if not e.age_max and ai.age_max:
        elig["age_max"] = ai.age_max
    if elig:
        update["eligibilite"] = e.model_copy(update=elig)
    return opp.model_copy(update=update)


class AIEnricher:
    """Appelle l'IA pour les nouvelles fiches d'un run, dans la limite du budget."""

    def __init__(self, cfg: Mapping[str, Any] | None, allowed_types: set[str],
                 env: Mapping[str, str] | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.cfg = {**DEFAULTS, **(cfg or {})}
        env = os.environ if env is None else env
        self.keys = {p: env.get(ENV_KEYS[p], "") for p in ENV_KEYS}
        self.providers = [p for p in self.cfg["providers"] if p in ENV_KEYS and self.keys.get(p)]
        self.allowed_types = allowed_types
        self.transport = transport
        self.calls = 0
        self.dead: set[str] = set()  # fournisseurs en quota ou en panne pour ce run
        self.stats: dict[str, int] = {}
        self.models: dict[str, list[str]] = {}  # modèles encore utilisables ce run
        self.discovered: set[str] = set()

    @property
    def active(self) -> bool:
        return bool(self.cfg["enabled"]) and bool(self.providers)

    @property
    def exhausted(self) -> bool:
        return (self.calls >= int(self.cfg["max_calls_per_run"])
                or all(p in self.dead for p in self.providers))

    def prompt(self, opp: Opportunity) -> str:
        text = opp.extrait[: int(self.cfg["max_input_chars"])]
        return PROMPT.format(types=", ".join(f'"{t}"' for t in sorted(self.allowed_types)),
                             titre=opp.titre, organisation=opp.organisation, url=opp.url,
                             texte=text)

    async def enrich(self, opp: Opportunity) -> Opportunity:
        """Fiche complétée par l'IA, ou la fiche d'origine si l'IA n'a pas pu répondre."""
        if not self.active or opp.resume or self.calls >= int(self.cfg["max_calls_per_run"]):
            return opp
        if self.calls and float(self.cfg["min_interval_s"]) > 0:
            await asyncio.sleep(float(self.cfg["min_interval_s"]))
        self.calls += 1
        prompt = self.prompt(opp)
        async with httpx.AsyncClient(timeout=float(self.cfg["timeout_s"]),
                                     transport=self.transport) as client:
            for provider in self.providers:
                if provider in self.dead:
                    continue
                try:
                    raw = await self._ask(client, provider, prompt)
                    fields = AIFields.model_validate(parse_json(raw))
                except (ProviderError, ValidationError) as exc:
                    log.warning("IA %s : %s, fournisseur suivant", provider,
                                str(exc).splitlines()[0][:120])
                    continue
                self.stats[provider] = self.stats.get(provider, 0) + 1
                return merge(opp, fields, self.allowed_types)
        log.info("IA indisponible pour %s : fiche gardée telle que les règles l'ont faite",
                 opp.short_id)
        return opp

    def _models(self, provider: str) -> list[str]:
        if provider not in self.models:
            self.models[provider] = list(self.cfg[f"{provider}_models"])
        return self.models[provider]

    async def _discover(self, client: httpx.AsyncClient, provider: str) -> list[str]:
        """Modèles réellement proposés par le fournisseur, les mieux adaptés d'abord.

        Les fournisseurs retirent leurs modèles sans prévenir (constaté le 2026-12-02 :
        gemini-2.5-flash-lite et gemini-2.5-flash répondaient 404). Plutôt que d'attendre
        une mise à jour de settings.yaml, on demande la liste au fournisseur.
        """
        if provider in self.discovered:
            return []
        self.discovered.add(provider)
        try:
            if provider == "gemini":
                resp = await client.get(GEMINI_LIST_URL, params={"pageSize": 200},
                                        headers={"x-goog-api-key": self.keys["gemini"]})
                data = resp.json() if resp.status_code == 200 else {}
                names = [m.get("name", "").removeprefix("models/") for m in data.get("models", [])
                         if "generateContent" in m.get("supportedGenerationMethods", [])]
            else:
                url = OPENAI_LIKE_URLS[provider].removesuffix("/chat/completions") + "/models"
                resp = await client.get(url, headers={
                    "Authorization": f"Bearer {self.keys[provider]}"})
                data = resp.json() if resp.status_code == 200 else {}
                names = [m.get("id", "") for m in data.get("data", [])]
        except (httpx.HTTPError, ValueError, AttributeError):
            return []
        names = [n for n in names if n and not RE_UNSUITABLE.search(n)]
        ranked: list[str] = []
        for wanted in self.cfg.get(f"{provider}_prefer", PREFER.get(provider, [])):
            ranked += sorted((n for n in names if wanted in n and n not in ranked), reverse=True)
        chosen = ranked[:3]
        log.info("IA %s : modèles disponibles retenus : %s", provider,
                 ", ".join(chosen) or "aucun")
        return chosen

    async def _ask(self, client: httpx.AsyncClient, provider: str, prompt: str) -> str:
        models = self._models(provider)
        while True:
            if not models:
                models += await self._discover(client, provider)
                if not models:
                    self.dead.add(provider)
                    raise ProviderError("aucun modèle disponible")
            model = models[0]
            try:
                if provider == "gemini":
                    resp = await client.post(
                        GEMINI_URL.format(model=model),
                        headers={"x-goog-api-key": self.keys["gemini"]},
                        json={"contents": [{"parts": [{"text": prompt}]}],
                              "generationConfig": {"responseMimeType": "application/json",
                                                   "temperature": 0.1}})
                else:
                    resp = await client.post(
                        OPENAI_LIKE_URLS[provider],
                        headers={"Authorization": f"Bearer {self.keys[provider]}"},
                        json={"model": model, "temperature": 0.1,
                              "response_format": {"type": "json_object"},
                              "messages": [{"role": "user", "content": prompt}]})
            except httpx.HTTPError as exc:
                raise ProviderError(f"réseau ({type(exc).__name__})") from exc
            if resp.status_code == 404:
                # Modèle retiré : on l'oublie pour le reste du run et on essaie le suivant.
                log.info("IA %s : modèle %s indisponible (404)", provider, model)
                models.remove(model)
                continue
            if resp.status_code in (401, 403, 429) or resp.status_code >= 500:
                # Clé refusée, quota du jour atteint ou panne : inutile de réessayer ce run.
                self.dead.add(provider)
                raise ProviderError(f"HTTP {resp.status_code}")
            if resp.status_code != 200:
                raise ProviderError(f"HTTP {resp.status_code}")
            try:
                data = resp.json()
                if provider == "gemini":
                    return data["candidates"][0]["content"]["parts"][0]["text"]
                return data["choices"][0]["message"]["content"]
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise ProviderError("réponse inattendue") from exc
