"""Retours par Telegram (section 6) : /postule <id>, /ignore <id>, /prepare <id>.

À chaque run, le crawler lit les messages reçus par le bot (getUpdates), garde ceux qui
viennent de ton chat (TELEGRAM_CHAT_ID) et les écrit dans la table `feedback`. Le statut
de la fiche change, et le bot confirme. Les messages d'autres personnes sont ignorés :
le bot est public, n'importe qui peut lui écrire.
"""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime

from crawler.notify.telegram import TelegramError, TelegramNotifier
from crawler.storage import Storage

log = logging.getLogger(__name__)

OFFSET_KEY = "telegram_offset"
ACTIONS = {"postule": "postulé", "ignore": "ignoré", "prepare": "à préparer"}
RE_COMMAND = re.compile(r"^/(postule|ignore|prepare)(?:@\w+)?\s+([0-9a-fA-F]{4,16})\s*$")
HELP = ("Commandes : /postule &lt;id&gt;, /ignore &lt;id&gt;, /prepare &lt;id&gt; "
        "(l'identifiant est en bas de chaque alerte).")


@dataclass
class FeedbackReport:
    applied: list[tuple[str, str]] = field(default_factory=list)  # (id de fiche, action)
    ignored_senders: int = 0
    errors: list[str] = field(default_factory=list)


def handle_text(db: Storage, text: str, at: str) -> tuple[str, tuple[str, str] | None]:
    """Applique une commande ; renvoie (réponse à envoyer, retour enregistré ou None)."""
    m = RE_COMMAND.match(text.strip())
    if not m:
        return HELP, None
    command, short_id = m.group(1), m.group(2).lower()
    matches = db.find_by_short_id(short_id)
    if not matches:
        return f"Identifiant inconnu : <code>{html.escape(short_id)}</code>", None
    if len(matches) > 1:
        return (f"Plusieurs fiches commencent par <code>{html.escape(short_id)}</code> : "
                "donne plus de caractères."), None
    opp = matches[0]
    action = ACTIONS[command]
    db.record_feedback(opp.id, action, at)
    db.set_status(opp.id, action)
    return f"✅ Noté : <b>{action}</b> — {html.escape(opp.titre)}", (opp.id, action)


async def read_feedback(db: Storage, notifier: TelegramNotifier, now: datetime
                        ) -> FeedbackReport:
    """Lit les nouveaux messages du bot et applique les retours. Ne lève jamais d'erreur."""
    report = FeedbackReport()
    if notifier.dry_run:
        return report
    offset = db.get_state(OFFSET_KEY)
    try:
        updates = await notifier.get_updates(int(offset) if offset else None)
    except TelegramError as exc:
        report.errors.append(str(exc))
        log.warning("%s", exc)
        return report
    at = now.isoformat(timespec="seconds")
    for update in updates:
        db.set_state(OFFSET_KEY, str(int(update["update_id"]) + 1))  # ne pas le relire
        message = update.get("message") or {}
        if str((message.get("chat") or {}).get("id")) != str(notifier.chat_id):
            report.ignored_senders += 1
            continue
        text = message.get("text") or ""
        if not text.startswith("/"):
            continue
        reply, applied = handle_text(db, text, at)
        if applied:
            report.applied.append(applied)
        try:
            await notifier.send(reply)
        except TelegramError as exc:
            report.errors.append(str(exc))
    if report.applied:
        log.info("Retours Telegram appliqués : %s",
                 ", ".join(f"{oid[:6]} {action}" for oid, action in report.applied))
    return report
