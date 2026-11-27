"""Logging setup with a filter that redacts secrets from every record."""
from __future__ import annotations

import logging
import sys
import threading

# Secrets learnt at runtime (e.g. ShiftTrack passwords decrypted from the database).
_RUNTIME_SECRETS: set[str] = set()
_LOCK = threading.Lock()


def register_secret(value: str) -> None:
    """Redact this value from every log record from now on."""
    if value and len(value) >= 4:
        with _LOCK:
            _RUNTIME_SECRETS.add(value)


class RedactingFilter(logging.Filter):
    def __init__(self, secrets: list[str]):
        super().__init__()
        self._static = {s for s in secrets if s}

    def _redact(self, text: str) -> str:
        with _LOCK:
            secrets = sorted(self._static | _RUNTIME_SECRETS, key=len, reverse=True)
        for s in secrets:
            text = text.replace(s, "***")
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # pragma: no cover
            return True
        redacted = self._redact(msg)
        if redacted != msg or record.args:
            record.msg, record.args = redacted, None
        if record.exc_text:
            record.exc_text = self._redact(record.exc_text)
        return True


def configure_logging(level: str, secrets: list[str]) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s [%(name)s] %(message)s"))
    handler.addFilter(RedactingFilter(secrets))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    # uvicorn installs its own handlers; route them through ours
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "apscheduler"):
        lg = logging.getLogger(name)
        lg.handlers[:] = []
        lg.propagate = True
