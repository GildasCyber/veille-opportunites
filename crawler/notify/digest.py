"""Résumé quotidien (section 6) : envoyé chaque matin par le workflow `daily`.

Il regroupe :
- les fiches de score 40 à 69 pas encore résumées ;
- les dates limites des 7 prochains jours (fiches non ignorées) ;
- les sources en échec depuis au moins 3 vérifications (aperçu de F13) ;
- les sources candidates trouvées par la découverte (F12), chacune une seule fois.

Telegram limite un message à 4096 caractères : un long résumé part en plusieurs messages.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from crawler.discover import known_ats
from crawler.models import Opportunity
from crawler.notify.telegram import MAX_MESSAGE_CHARS, TelegramNotifier
from crawler.score import alert_level
from crawler.storage import Storage
from crawler.urls import registered_domain

DEADLINE_DAYS = 7
BROKEN_AFTER = 3  # échecs consécutifs avant de signaler une source
CANDIDATES_MAX = 5  # sources candidates proposées par résumé (les plus citées)
ACTIVE_STATUSES = ["nouveau", "alerté", "à préparer"]


@dataclass
class Digest:
    to_review: list[Opportunity] = field(default_factory=list)
    deadlines: list[Opportunity] = field(default_factory=list)
    broken: list[tuple[str, int, str]] = field(default_factory=list)  # id, échecs, statut
    candidates: list[dict[str, Any]] = field(default_factory=list)  # F12

    @property
    def empty(self) -> bool:
        return not (self.to_review or self.deadlines or self.broken or self.candidates)


def collect(db: Storage, now: datetime, score_cfg: dict[str, Any] | None = None) -> Digest:
    digest = Digest()
    today = now.date()
    for opp in db.list_opportunities(statuses=ACTIVE_STATUSES):
        # « immediat » aussi : une fiche bien notée d'un relais ou d'une recherche par
        # mots-clés n'a pas eu d'alerte immédiate, elle passe par le résumé.
        # Les fiches de l'inventaire initial (offres déjà en ligne) restent sur le tableau
        # de bord : sinon le premier résumé en listerait des centaines.
        if alert_level(opp, score_cfg) in ("resume", "immediat") \
                and not db.has_alert(opp.id, "resume") and not db.has_alert(opp.id, "immediat") \
                and opp.origine != "inventaire":
            digest.to_review.append(opp)
        if opp.date_limite and today <= opp.date_limite <= today + timedelta(DEADLINE_DAYS) \
                and alert_level(opp, score_cfg) != "exclu":
            digest.deadlines.append(opp)
    digest.to_review.sort(key=lambda o: -o.score)
    digest.deadlines.sort(key=lambda o: o.date_limite)
    digest.broken = db.failing_sources(BROKEN_AFTER)
    digest.candidates = [c for c in db.list_candidates(registry_keys(db))
                         if not c["annoncee_le"]][:CANDIDATES_MAX]
    return digest


def registry_keys(db: Storage) -> set[str]:
    """Domaines et comptes ATS déjà au registre : un candidat ajouté depuis disparaît."""
    urls = [s.url for s in db.get_sources()]
    return {registered_domain(u) for u in urls} | known_ats(urls)


def _line(opp: Opportunity) -> str:
    e = html.escape
    deadline = f" · limite {opp.date_limite.strftime('%d/%m')}" if opp.date_limite else ""
    return (f'• <a href="{e(opp.url, quote=True)}">{e(opp.titre[:120])}</a> — '
            f"{e(opp.organisation)} · {opp.score}/100{deadline} · <code>{opp.short_id}</code>")


def format_digest(digest: Digest, now: datetime) -> list[str]:
    """Le résumé en un ou plusieurs messages Telegram (HTML)."""
    blocks = [f"☀️ <b>Résumé du {now.strftime('%d/%m/%Y')}</b>"]
    if digest.empty:
        blocks.append("Rien de nouveau à signaler.")
    if digest.to_review:
        blocks.append(f"\n<b>À regarder ({len(digest.to_review)})</b>")
        blocks += [_line(o) for o in digest.to_review]
    if digest.deadlines:
        count = len(digest.deadlines)
        blocks.append(f"\n<b>Dates limites sous {DEADLINE_DAYS} jours ({count})</b>")
        blocks += [_line(o) for o in digest.deadlines]
    if digest.broken:
        blocks.append(f"\n<b>Sources en échec ({len(digest.broken)})</b>")
        blocks += [f"• <code>{html.escape(sid)}</code> : {n} échecs ({html.escape(status)})"
                   for sid, n, status in digest.broken]
    if digest.candidates:
        blocks.append(f"\n<b>Sources à ajouter ? ({len(digest.candidates)})</b>\n"
                      "Citées par les sites relais, pas encore suivies. Pour en suivre une, "
                      "colle sa ligne dans config/sources.csv (famille et types à préciser).")
        for c in digest.candidates:
            blocks.append(f"• <b>{html.escape(str(c['domaine']))}</b> — citée "
                          f"{c['mentions']} fois, ex. « {html.escape(str(c['exemple'])[:90])} »\n"
                          f"<code>{html.escape(str(c['proposition']))}</code>")
    if digest.to_review:
        blocks.append("\nRépondre : /postule &lt;id&gt; · /ignore &lt;id&gt; · /prepare &lt;id&gt;")
    messages, current = [], ""
    for block in blocks:
        if current and len(current) + len(block) + 1 > MAX_MESSAGE_CHARS:
            messages.append(current)
            current = ""
        current = f"{current}\n{block}" if current else block
    messages.append(current)
    return messages


async def send_digest(db: Storage, notifier: TelegramNotifier, now: datetime,
                      score_cfg: dict[str, Any] | None = None) -> Digest:
    """Envoie le résumé puis note les fiches résumées (elles ne reviendront pas demain)."""
    digest = collect(db, now, score_cfg)
    for message in format_digest(digest, now):
        await notifier.send(message)
    sent_at = now.isoformat(timespec="seconds")
    for opp in digest.to_review:
        db.record_alert(opp.source_id, "telegram", "resume", sent_at, opp.id)
    db.mark_candidates_announced([str(c["domaine"]) for c in digest.candidates], sent_at)
    return digest
