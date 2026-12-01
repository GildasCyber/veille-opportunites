"""Tests des retours /postule, /ignore, /prepare (fausse API Telegram)."""

import json
from datetime import UTC, datetime

import httpx

from crawler.models import Opportunity
from crawler.notify.feedback import OFFSET_KEY, handle_text, read_feedback
from crawler.notify.telegram import TelegramNotifier
from crawler.storage import Storage

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
AT = "2026-12-01T09:00:00+00:00"


class Bot:
    def __init__(self, updates: list[dict], status: int = 200) -> None:
        self.updates, self.status = updates, status
        self.sent: list[str] = []
        self.offsets: list[str | None] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getUpdates"):
            self.offsets.append(request.url.params.get("offset"))
            return httpx.Response(self.status, json={"ok": True, "result": self.updates})
        self.sent.append(json.loads(request.content)["text"])
        return httpx.Response(200, json={"ok": True})

    def notifier(self) -> TelegramNotifier:
        return TelegramNotifier("1:fake", "42", transport=httpx.MockTransport(self.handler))


def update(uid: int, text: str, chat: int = 42) -> dict:
    return {"update_id": uid, "message": {"chat": {"id": chat}, "text": text}}


def db_with_fiche() -> Storage:
    db = Storage(":memory:")
    db.save_opportunity(Opportunity(id="abc123def4567890", titre="Bourse IA", statut="alerté"))
    return db


async def test_commands_update_status_and_feedback():
    bot = Bot([update(10, "/postule abc123"), update(11, "/ignore@VeilleBot ABC123")])
    with db_with_fiche() as db:
        report = await read_feedback(db, bot.notifier(), NOW)
        assert report.applied == [("abc123def4567890", "postulé"),
                                  ("abc123def4567890", "ignoré")]
        assert db.get_opportunity("abc123def4567890").statut == "ignoré"
        assert db.count("feedback") == 2
        assert db.get_state(OFFSET_KEY) == "12"
        assert "Noté" in bot.sent[0] and "Bourse IA" in bot.sent[0]
        # Au run suivant, on demande seulement les messages après le dernier lu.
        bot.updates = []
        await read_feedback(db, bot.notifier(), NOW)
        assert bot.offsets == [None, "12"]


async def test_messages_from_strangers_are_ignored():
    bot = Bot([update(5, "/ignore abc123", chat=999)])
    with db_with_fiche() as db:
        report = await read_feedback(db, bot.notifier(), NOW)
        assert report.ignored_senders == 1 and report.applied == []
        assert db.get_opportunity("abc123def4567890").statut == "alerté"
        assert bot.sent == []  # on ne répond pas aux inconnus


def test_unknown_or_malformed_commands():
    with db_with_fiche() as db:
        reply, applied = handle_text(db, "/prepare ffffff", AT)
        assert "Identifiant inconnu" in reply and applied is None
        reply, applied = handle_text(db, "/postule", AT)
        assert "Commandes" in reply and applied is None
        db.save_opportunity(Opportunity(id="abc123ffff000000", titre="Autre"))
        reply, _ = handle_text(db, "/prepare abc123", AT)
        assert "Plusieurs fiches" in reply
        _, applied = handle_text(db, "/prepare abc123d", AT)
        assert applied == ("abc123def4567890", "à préparer")


async def test_telegram_error_does_not_raise_and_hides_token():
    bot = Bot([], status=502)
    with db_with_fiche() as db:
        report = await read_feedback(db, bot.notifier(), NOW)
        assert report.errors and "1:fake" not in report.errors[0]


async def test_dry_run_reads_nothing():
    with db_with_fiche() as db:
        report = await read_feedback(db, TelegramNotifier(None, None), NOW)
        assert report.applied == [] and report.errors == []
