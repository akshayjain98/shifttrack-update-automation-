"""Persists the Playwright storage state (cookies/localStorage) encrypted at rest.

The state lets us reuse an authenticated ShiftTrack session ("Keep me signed in") instead of
logging in on every run. It is encrypted with a key derived from APP_SECRET_KEY, is never
returned by any API, and can be wiped from the dashboard.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from app.core.security import decrypt_bytes, encrypt_bytes, fingerprint

log = logging.getLogger(__name__)


class SessionManager:
    def __init__(self, browser_dir: Path, account: str, name: str = "storage_state"):
        # name="storage_state": Playwright cookies/localStorage; name="api_token": API-mode bearer token.
        self.path = browser_dir / f"{name}.enc"
        self.meta_path = browser_dir / f"{name}.meta.json"
        self.account_fp = fingerprint(account) if account else ""

    def load(self) -> dict | None:
        if not self.path.exists():
            return None
        try:
            meta = json.loads(self.meta_path.read_text()) if self.meta_path.exists() else {}
        except ValueError:
            meta = {}
        if meta.get("account") != self.account_fp:
            log.info("Stored session belongs to a different account; ignoring it")
            self.clear()
            return None
        raw = decrypt_bytes(self.path.read_bytes())
        if raw is None:
            log.warning("Stored session could not be decrypted (secret changed?); discarding")
            self.clear()
            return None
        try:
            return json.loads(raw)
        except ValueError:
            self.clear()
            return None

    def save(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(encrypt_bytes(json.dumps(state).encode()))
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)
        self.meta_path.write_text(json.dumps({"account": self.account_fp}))

    def clear(self) -> None:
        for p in (self.path, self.meta_path):
            p.unlink(missing_ok=True)

    def exists(self) -> bool:
        return self.path.exists()
