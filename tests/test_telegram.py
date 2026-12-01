import json

import httpx
import pytest

from crawler.detect import Change
from crawler.notify.telegram import TelegramError, TelegramNotifier, format_alert
from tests.conftest import make_source

TOKEN = "123456:ABC-fake-token"


def change(**kw) -> Change:
    base = dict(first_seen=False, changed=True, added=["Applications open <now>"], opened=[])
    base.update(kw)
    return Change(**base)


def test_format_alert_contains_key_fields_and_escapes_html():
    src = make_source(organisation="AWS & Co", types="Formation / bootcamp; Certification",
                      url="https://ex.org/p?a=1&b=2")
    text = format_alert(src, change())
    assert "🔔 <b>Changement détecté</b>" in text
    assert "AWS &amp; Co" in text
    assert "Formation / bootcamp, Certification" in text
    assert "B — éclair" in text
    assert "Applications open &lt;now&gt;" in text
    assert 'href="https://ex.org/p?a=1&amp;b=2"' in text


def test_format_alert_opening():
    text = format_alert(make_source(), change(opened=["apply"]))
    assert text.startswith("🚀 <b>Ouverture probable</b>")
    assert "Mots apparus : apply" in text


async def test_send_posts_to_bot_api():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"ok": True})

    notifier = TelegramNotifier(TOKEN, "42", transport=httpx.MockTransport(handler))
    await notifier.send("bonjour")
    assert seen["path"] == f"/bot{TOKEN}/sendMessage"
    assert seen["body"] == {"chat_id": "42", "text": "bonjour", "parse_mode": "HTML",
                            "disable_web_page_preview": True}
    assert notifier.sent == ["bonjour"]


async def test_dry_run_without_token(caplog):
    notifier = TelegramNotifier(None, None)
    assert notifier.dry_run
    with caplog.at_level("INFO"):
        await notifier.send("message test")
    assert "message test" in caplog.text
    assert notifier.sent == ["message test"]


async def test_client_error_raises_without_leaking_token():
    def handler(request):
        return httpx.Response(400, json={"ok": False, "description": "Bad Request: chat not found"})

    notifier = TelegramNotifier(TOKEN, "42", transport=httpx.MockTransport(handler))
    with pytest.raises(TelegramError) as exc:
        await notifier.send("x")
    assert "chat not found" in str(exc.value)
    assert TOKEN not in str(exc.value)


async def test_network_error_does_not_leak_token(monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr("crawler.notify.telegram.asyncio.sleep", no_sleep)

    def handler(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    notifier = TelegramNotifier(TOKEN, "42", transport=httpx.MockTransport(handler))
    with pytest.raises(TelegramError) as exc:
        await notifier.send("x")
    assert TOKEN not in str(exc.value)
    assert exc.value.__cause__ is None or TOKEN not in str(exc.value.__cause__)


def test_from_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    assert not TelegramNotifier.from_env().dry_run
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    assert TelegramNotifier.from_env().dry_run


def test_format_opportunity_has_required_fields():
    from datetime import date

    from crawler.models import Opportunity
    from crawler.notify.telegram import format_opportunity

    opp = Opportunity(id="abc123def456", titre="Bourse <IA>", organisation="AIMS",
                      type="Bourse d'études", date_limite=date(2027, 1, 15), cout="gratuit",
                      score=85, raison="éligibilité 40 (Afrique)", url="https://ex.org/b?a=1&b=2",
                      extrait="Bourse <IA>")
    text = format_opportunity(opp)
    assert "Nouvelle opportunité" in text and "<b>Bourse &lt;IA&gt;</b>" in text
    assert "Date limite : 15/01/2027" in text and "85/100" in text
    assert "éligibilité 40 (Afrique)" in text
    assert 'href="https://ex.org/b?a=1&amp;b=2"' in text
    assert "/postule abc123" in text
    assert "Ouverture probable" in format_opportunity(opp, opened=["ouvert"])
