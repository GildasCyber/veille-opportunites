"""Collecteur `telegram` : canaux Telegram publics qui relaient des bourses et formations.

Un canal public a une page web de prévisualisation, `https://t.me/s/<canal>`, lisible sans
compte ni connexion : elle montre les ~20 derniers messages. On lit cette page (mêmes règles
de politesse que partout : robots.txt, 1 requête toutes les 5 s par site), et chaque message
devient un élément de liste, comme une entrée de flux RSS.

Le lien gardé pour un message est le premier lien externe qu'il contient (souvent la page
officielle ou l'article du relais), sinon le lien du message lui-même. Aucun compte
Telegram, aucune session, aucun secret : rien n'est contourné.

Ajouter un canal = une ligne dans `config/sources.csv` avec la méthode `telegram` et
l'adresse `https://t.me/s/<canal>` (ou `https://t.me/<canal>`, corrigée toute seule).
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from selectolax.lexbor import LexborHTMLParser, LexborNode

from crawler.collectors.base import CollectResult, Item, UnsupportedSource, register
from crawler.http import PoliteClient
from crawler.models import Source

METHOD = "telegram"
TITLE_MAX = 150
EXTRA_MAX = 400
TELEGRAM_HOSTS = {"t.me", "telegram.me", "telegram.org"}
RE_CHANNEL = re.compile(r"^/(?:s/)?([A-Za-z0-9_]{4,64})/?$")


def preview_url(url: str) -> str:
    """Adresse de la page publique du canal : https://t.me/s/<canal>."""
    parts = urlsplit(url)
    m = RE_CHANNEL.match(parts.path)
    if parts.netloc.lower() not in {"t.me", "telegram.me"} or not m:
        raise UnsupportedSource(f"adresse de canal Telegram invalide : {url}")
    return f"https://t.me/s/{m.group(1)}"


def _text(node: LexborNode) -> str:
    """Texte du message, avec un saut de ligne à chaque <br>."""
    html = (node.html or "").replace("<br>", "\n").replace("<br/>", "\n")
    text = LexborHTMLParser(html).text(separator="")
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def _external_link(node: LexborNode) -> str:
    for a in node.css("a[href]"):
        href = a.attributes.get("href") or ""
        host = urlsplit(href).netloc.lower().removeprefix("www.")
        if href.startswith(("https://", "http://")) and host not in TELEGRAM_HOSTS:
            return href
    return ""


def parse_channel(html: str) -> list[Item]:
    """Messages de la page publique d'un canal, du plus ancien au plus récent."""
    items = []
    for msg in LexborHTMLParser(html).css(".tgme_widget_message"):
        body = msg.css_first(".tgme_widget_message_text")
        if body is None:  # photo ou fichier sans texte : rien à lire
            continue
        text = _text(body)
        if not text:
            continue
        post = msg.css_first("a.tgme_widget_message_date")
        post_url = (post.attributes.get("href") or "") if post is not None else ""
        when = msg.css_first("time[datetime]")
        date = (when.attributes.get("datetime") or "")[:10] if when is not None else ""
        title, _, rest = text.partition("\n")
        if len(title) > TITLE_MAX:
            title = title[: TITLE_MAX - 1].rsplit(" ", 1)[0] + "…"
        rest = " ".join(rest.split())
        if len(rest) > EXTRA_MAX:
            rest = rest[: EXTRA_MAX - 1].rsplit(" ", 1)[0] + "…"
        url = _external_link(body) or post_url
        if not url:
            continue
        items.append(Item(title=title, url=url, extra=" · ".join(p for p in (date, rest) if p)))
    return items


@register(METHOD)
async def collect_telegram(source: Source, client: PoliteClient) -> CollectResult:
    resp = await client.get(preview_url(source.url))
    return CollectResult(kind="items", items=parse_channel(resp.text))
