from __future__ import annotations

import re
from datetime import date, datetime, timezone

from app.core.config import get_settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def local_today() -> date:
    return datetime.now(get_settings().tz).date()


def truncate(text: str | None, n: int = 160) -> str:
    if not text:
        return ""
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


_SECRETISH = re.compile(r"(password|passwd|token|cookie|authorization|api[_-]?key)\s*[:=]\s*\S+", re.I)


def sanitize_error(message: str) -> str:
    """Strip configured secrets and secret-looking key/value pairs from error text before persisting it."""
    for s in get_settings().secret_values():
        message = message.replace(s, "***")
    message = _SECRETISH.sub(lambda m: m.group(1) + "=***", message)
    return message[:4000]
