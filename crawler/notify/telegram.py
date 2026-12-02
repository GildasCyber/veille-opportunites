"""F10 — Alertes Telegram via l'API Bot (https://core.telegram.org/bots/api).

Le token n'est jamais écrit dans un message d'erreur ni dans le journal : l'URL de l'API
le contient, donc on ne laisse jamais remonter une exception httpx telle quelle.
Sans token ni chat_id, le notificateur passe en mode simulation et écrit l'alerte dans
le journal : pratique pour tester en local.
"""

from __future__ import annotations

import asyncio
import html
import logging
import os

import httpx

from crawler.detect import Change
from crawler.models import Opportunity, Source

log = logging.getLogger(__name__)

API_BASE = "https://api.telegram.org"
MAX_MESSAGE_CHARS = 4096
SPEED_LABELS = {"A": "A — récurrente", "B": "B — éclair", "C": "C — signal précurseur"}


class TelegramError(Exception):
    """Échec d'envoi ; le message ne contient jamais le token."""


def format_alert(source: Source, change: Change, excerpt_max_chars: int = 600) -> str:
    """Message en HTML Telegram (seules <b>, <i>, <a>, <code>, <pre> sont permises)."""
    e = html.escape
    head = "🚀 <b>Ouverture probable</b>" if change.opened else "🔔 <b>Changement détecté</b>"
    lines = [
        head,
        f"<b>{e(source.organisation)}</b>",
    ]
    if source.types:
        lines.append(f"Type : {e(', '.join(source.types))}")
    lines.append(f"Vitesse : {e(SPEED_LABELS.get(source.vitesse, source.vitesse))}")
    if change.opened:
        lines.append(f"Mots apparus : {e(', '.join(change.opened))}")
    excerpt = change.excerpt(excerpt_max_chars)
    if excerpt:
        lines += ["", "<b>Nouveau :</b>", f"<i>{e(excerpt)}</i>"]
    lines += ["", f'<a href="{e(source.url, quote=True)}">Voir la source</a>',
              f"<code>{e(source.id)}</code>"]
    text = "\n".join(lines)
    if len(text) > MAX_MESSAGE_CHARS:  # garde-fou : l'extrait est déjà limité
        text = text[: MAX_MESSAGE_CHARS - 1] + "…"
    return text


COST_LABELS = {"gratuit": "gratuit / financé", "partiel": "partiellement financé",
               "payant": "payant", "inconnu": "inconnu"}


def format_opportunity(opp: Opportunity, opened: list[str] | None = None,
                       excerpt_max_chars: int = 600) -> str:
    """Alerte immédiate d'une fiche (section 6) : titre, organisation, type, date limite,
    score et sa raison, lien officiel, et l'identifiant court pour répondre au bot."""
    e = html.escape
    head = "🚀 <b>Ouverture probable</b>" if opened else "🔔 <b>Nouvelle opportunité</b>"
    lines = [head, f"<b>{e(opp.titre)}</b>", e(opp.organisation)]
    if opp.type:
        lines.append(f"Type : {e(opp.type)}")
    lines.append(f"Date limite : {opp.date_limite.strftime('%d/%m/%Y')}" if opp.date_limite
                 else "Date limite : non trouvée")
    lines.append(f"Coût : {COST_LABELS.get(opp.cout, opp.cout)}")
    lines.append(f"Score : <b>{opp.score}/100</b>")
    if opp.raison:
        lines.append(f"<i>{e(opp.raison)}</i>")
    if opened:
        lines.append(f"Mots apparus : {e(', '.join(opened))}")
    extract = opp.extrait.strip()
    if opp.resume:
        lines += ["", f"📝 {e(opp.resume)}"]
    elif extract and extract != opp.titre:
        if len(extract) > excerpt_max_chars:
            extract = extract[: excerpt_max_chars - 1] + "…"
        lines += ["", f"<i>{e(extract)}</i>"]
    lines += ["", f'<a href="{e(opp.url, quote=True)}">Lien officiel</a>',
              f"Répondre : /postule {opp.short_id} · /ignore {opp.short_id}"
              f" · /prepare {opp.short_id}"]
    text = "\n".join(lines)
    if len(text) > MAX_MESSAGE_CHARS:
        text = text[: MAX_MESSAGE_CHARS - 1] + "…"
    return text


class TelegramNotifier:
    def __init__(self, token: str | None, chat_id: str | None,
                 transport: httpx.AsyncBaseTransport | None = None,
                 timeout_s: float = 20.0) -> None:
        self._token = token or None
        self.chat_id = chat_id or None
        self._transport = transport
        self._timeout = timeout_s
        self.sent: list[str] = []  # messages envoyés (ou simulés) pendant ce run

    @classmethod
    def from_env(cls) -> TelegramNotifier:
        return cls(os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID"))

    @property
    def dry_run(self) -> bool:
        return not (self._token and self.chat_id)

    async def send(self, text: str) -> None:
        if self.dry_run:
            log.info("[simulation Telegram, aucun token configuré]\n%s", text)
            self.sent.append(text)
            return
        payload = {"chat_id": self.chat_id, "text": text, "parse_mode": "HTML",
                   "disable_web_page_preview": True}
        url = f"{API_BASE}/bot{self._token}/sendMessage"
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout) as client:
            for attempt in range(1, 4):
                try:
                    resp = await client.post(url, json=payload)
                except httpx.HTTPError as exc:
                    # On ne réutilise pas str(exc) : il peut contenir l'URL, donc le token.
                    error = f"erreur réseau ({type(exc).__name__})"
                else:
                    if resp.status_code == 200:
                        self.sent.append(text)
                        return
                    error = f"HTTP {resp.status_code}"
                    try:
                        body = resp.json()
                    except ValueError:
                        body = {}
                    description = str(body.get("description", ""))[:200]
                    if description:
                        error += f" : {description}"
                    if resp.status_code == 429:  # trop de messages : Telegram dit combien attendre
                        retry = int((body.get("parameters") or {}).get("retry_after", 5))
                        await asyncio.sleep(min(retry, 30))
                        continue
                    if 400 <= resp.status_code < 500:
                        break  # erreur de notre côté (chat_id faux…) : inutile de réessayer
                if attempt < 3:
                    await asyncio.sleep(2 * attempt)
        raise TelegramError(f"Envoi Telegram échoué : {error}")

    async def get_updates(self, offset: int | None = None) -> list[dict]:
        """Messages reçus par le bot depuis `offset` (méthode getUpdates, sans serveur).

        Telegram garde les messages 24 h : un run toutes les 15 min les lit tous.
        """
        if self.dry_run:
            return []
        params: dict[str, object] = {"timeout": 0, "allowed_updates": '["message"]'}
        if offset is not None:
            params["offset"] = offset
        url = f"{API_BASE}/bot{self._token}/getUpdates"
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout) as client:
            try:
                resp = await client.get(url, params=params)
            except httpx.HTTPError as exc:
                raise TelegramError(f"Lecture des messages échouée : erreur réseau "
                                    f"({type(exc).__name__})") from None
        if resp.status_code != 200:
            raise TelegramError(f"Lecture des messages échouée : HTTP {resp.status_code}")
        return list(resp.json().get("result", []))
