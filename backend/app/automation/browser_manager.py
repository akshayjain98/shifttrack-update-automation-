"""Chromium lifecycle. One short-lived browser per job; never exposes a remote-debugging port."""
from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Iterator
from dataclasses import dataclass

from playwright.sync_api import BrowserContext, Page, sync_playwright

from app.automation.credentials import AccountCredentials
from app.automation.session_manager import SessionManager
from app.core.config import Settings

log = logging.getLogger(__name__)


@dataclass
class BrowserSession:
    context: BrowserContext
    page: Page
    sessions: SessionManager

    def persist(self) -> None:
        self.sessions.save(self.context.storage_state())


@contextlib.contextmanager
def open_browser(cfg: Settings, creds: AccountCredentials | None, *, reuse_session: bool = True) -> Iterator[BrowserSession]:
    """Browser mode is single-account (the default account); its cookies stay in <data>/browser."""
    headless = cfg.browser_headless
    if not headless and not os.environ.get("DISPLAY"):
        log.warning("BROWSER_HEADLESS=false but no DISPLAY is available (Docker?) - running headless")
        headless = True

    sessions = SessionManager(cfg.browser_dir, creds.username if creds else "")
    with sync_playwright() as pw:
        # Playwright talks to Chromium over a pipe; no --remote-debugging-port is opened.
        browser = pw.chromium.launch(headless=headless, args=["--disable-dev-shm-usage"])
        try:
            context = browser.new_context(
                storage_state=sessions.load() if reuse_session else None,
                viewport={"width": 1366, "height": 900},
                locale="en-IN",
                timezone_id=cfg.app_timezone,
                accept_downloads=False,
            )
            context.set_default_timeout(cfg.browser_timeout)
            context.set_default_navigation_timeout(cfg.browser_timeout)
            page = context.new_page()
            yield BrowserSession(context=context, page=page, sessions=sessions)
        finally:
            browser.close()
