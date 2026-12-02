"""Tests du résumé quotidien (section 6)."""

from datetime import UTC, date, datetime

import httpx

from crawler.models import Opportunity
from crawler.notify.digest import collect, format_digest, send_digest
from crawler.notify.telegram import MAX_MESSAGE_CHARS, TelegramNotifier
from crawler.storage import Snapshot, Storage
from tests.conftest import make_source

NOW = datetime(2026, 12, 1, 6, 35, tzinfo=UTC)


def opp(id: str, score: int, **kw) -> Opportunity:
    base = dict(id=id, titre=f"Offre {id}", organisation="Org", score=score,
                url=f"https://ex.org/{id}", source_id="ex",
                premiere_detection="2026-11-30T10:00:00+00:00")
    base.update(kw)
    return Opportunity.model_validate(base)


def fill(db: Storage) -> None:
    db.save_opportunity(opp("mid1", 55))
    db.save_opportunity(opp("mid2", 65))
    db.save_opportunity(opp("low", 20))
    db.save_opportunity(opp("high", 90, date_limite=date(2026, 12, 5), statut="alerté"))
    db.save_opportunity(opp("skip", 60, date_limite=date(2026, 12, 3), statut="ignoré"))
    db.save_opportunity(opp("scam", 60, drapeaux=["arnaque : visa garanti"]))
    db.record_alert("ex", "telegram", "immediat", "2026-11-30T10:00:00+00:00", "high")
    # Bien notée mais venue d'un relais : pas d'alerte immédiate, donc dans le résumé.
    db.save_opportunity(opp("relay", 80))


def test_collect_sections():
    with Storage(":memory:") as db:
        fill(db)
        db.sync_sources([make_source(id="ex"), make_source(id="ok")])
        db.save_snapshot(Snapshot("ex", echecs_consecutifs=3, statut="erreur : HTTP 500"))
        db.save_snapshot(Snapshot("ok", echecs_consecutifs=1))
        d = collect(db, NOW)
        assert [o.id for o in d.to_review] == ["relay", "mid2", "mid1"]  # meilleur d'abord
        assert [o.id for o in d.deadlines] == ["high"]
        assert d.broken == [("ex", 3, "erreur : HTTP 500")]


async def test_send_digest_once_per_fiche():
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.content.decode())
        return httpx.Response(200, json={"ok": True})

    notifier = TelegramNotifier("1:fake", "42", transport=httpx.MockTransport(handler))
    with Storage(":memory:") as db:
        fill(db)
        d = await send_digest(db, notifier, NOW)
        assert len(d.to_review) == 3 and len(sent) == 1
        assert "Offre mid2" in sent[0] and "Offre low" not in sent[0]
        d2 = await send_digest(db, notifier, NOW)
        assert d2.to_review == []  # déjà résumées hier
        assert [o.id for o in d2.deadlines] == ["high"]  # la date limite revient chaque jour


def test_empty_digest_says_so():
    assert "Rien de nouveau" in format_digest(collect(Storage(":memory:"), NOW), NOW)[0]


def test_long_digest_is_split():
    with Storage(":memory:") as db:
        for i in range(80):
            db.save_opportunity(opp(f"o{i:03d}", 50, titre="Bourse " + "x" * 100))
        messages = format_digest(collect(db, NOW), NOW)
        assert len(messages) > 1
        assert all(len(m) <= MAX_MESSAGE_CHARS for m in messages)
