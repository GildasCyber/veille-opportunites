"""N7 : aucun secret dans les journaux ni dans le dépôt."""

import logging
import re
import subprocess
from pathlib import Path

from crawler.logsafe import MASK, RedactSecrets, setup_logging

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "987654321:AAH" + "x" * 32  # faux token, construit pour ne pas ressembler à un vrai


def test_known_secret_is_masked_in_message_and_args(caplog):
    logger = logging.getLogger("test.redact")
    caplog.handler.addFilter(RedactSecrets(["mon-chat-id-12345"]))
    with caplog.at_level(logging.INFO):
        logger.info("envoi vers %s", "mon-chat-id-12345")
    assert "mon-chat-id-12345" not in caplog.text
    assert MASK in caplog.text


def test_token_shape_is_masked_even_if_unknown():
    assert RedactSecrets([]).redact(f"url https://api.telegram.org/bot{TOKEN}/send") == \
        f"url https://api.telegram.org/bot{MASK}/send"


def test_short_values_are_not_used_as_secrets():
    assert RedactSecrets(["42"]).redact("chat 42") == "chat 42"


def test_exception_text_is_masked():
    f = RedactSecrets([])
    try:
        raise RuntimeError(f"boom {TOKEN}")
    except RuntimeError:
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "erreur", (), None)
        import sys

        record.exc_info = sys.exc_info()
    f.filter(record)
    assert TOKEN not in record.exc_text


def test_setup_logging_silences_httpx_and_installs_filter(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    setup_logging()
    try:
        assert logging.getLogger("httpx").level == logging.WARNING
        handler = logging.getLogger().handlers[0]
        assert any(isinstance(f, RedactSecrets) and TOKEN in f.secrets for f in handler.filters)
    finally:
        logging.getLogger().handlers.clear()


def test_no_secret_in_tracked_files():
    """Garde-fou : aucun fichier suivi par git ne contient un token ou un fichier .env."""
    try:
        files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True,  # noqa: S607
                               check=True).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        return  # pas de dépôt git (archive) : rien à vérifier
    token_re = re.compile(r"(?<!\d)\d{8,10}:AA[A-Za-z0-9_-]{33}\b")
    for name in files:
        assert not name.endswith((".env", ".session")), name
        path = ROOT / name
        if path.suffix in {".db", ".png", ".jpg", ".xlsx"} or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert not token_re.search(text), f"token Telegram trouvé dans {name}"


def test_google_alerts_feed_urls_are_masked(monkeypatch):
    from crawler.logsafe import secrets_from_env

    monkeypatch.setenv("GOOGLE_ALERTS_FEEDS",
                       "k19=https://www.google.com/alerts/feeds/111/222\nk20=https://x.test/f/3")
    f = RedactSecrets(secrets_from_env())
    assert f.redact("échec sur https://www.google.com/alerts/feeds/111/222 (404)") == \
        f"échec sur {MASK} (404)"
    assert "x.test/f/3" not in f.redact("https://x.test/f/3")
