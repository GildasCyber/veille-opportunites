"""N7 — Aucun secret dans les journaux.

- `RedactSecrets` remplace dans chaque ligne de journal la valeur des secrets connus
  (lus dans l'environnement) par « *** » ;
- `setup_logging` installe ce filtre et fait taire le journal INFO de httpx, qui écrit
  l'URL complète de chaque requête (l'URL de l'API Telegram contient le token).

GitHub masque aussi les secrets dans ses logs : c'est une seconde ceinture, pas la seule.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable

SECRET_ENV_VARS = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GEMINI_API_KEY", "GROQ_API_KEY",
                   "NVIDIA_API_KEY", "RELIEFWEB_APPNAME")
# Forme d'un token de bot Telegram : 123456789:AAAbbb… (35 caractères après les deux-points).
TELEGRAM_TOKEN_RE = re.compile(r"(?<!\d)\d{6,12}:[A-Za-z0-9_-]{30,}\b")
MASK = "***"


class RedactSecrets(logging.Filter):
    def __init__(self, secrets: Iterable[str]) -> None:
        super().__init__()
        # Les valeurs trop courtes masqueraient des mots ordinaires : on les ignore.
        self.secrets = sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True)

    def redact(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, MASK)
        return TELEGRAM_TOKEN_RE.sub(MASK, text)

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        record.msg = self.redact(message)
        record.args = ()
        if record.exc_text:
            record.exc_text = self.redact(record.exc_text)
        return True


# Secret à plusieurs valeurs (« k19=https://… » par ligne) : chaque adresse est masquée.
MULTI_SECRET_ENV_VARS = ("GOOGLE_ALERTS_FEEDS",)


def secrets_from_env() -> list[str]:
    values = [os.environ.get(name, "") for name in SECRET_ENV_VARS]
    for name in MULTI_SECRET_ENV_VARS:
        for part in os.environ.get(name, "").replace(",", "\n").splitlines():
            values.append(part.partition("=")[2].strip() or part.strip())
    return values


def setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s : %(message)s",
        force=True,
    )
    redact = RedactSecrets(secrets_from_env())
    for handler in logging.getLogger().handlers:
        handler.addFilter(redact)
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
