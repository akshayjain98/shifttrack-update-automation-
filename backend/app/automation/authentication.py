"""ShiftTrack login. Selectors come from the mapping (verified against the live login page)."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from urllib.parse import urljoin

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from app.automation.credentials import AccountCredentials
from app.automation.errors import AuthenticationError, ConfigurationError, ManualInterventionRequired
from app.automation.locators import any_visible, describe, find_visible, resolve
from app.automation.mapping import LoginSpec
from app.core.config import Settings

log = logging.getLogger(__name__)
StepLogger = Callable[[str], None]


def settle(page: Page, timeout_ms: int = 8000) -> None:
    """Wait for the SPA to finish its initial requests (best effort)."""
    try:
        page.wait_for_load_state("networkidle", timeout=timeout_ms)
    except PlaywrightError:
        pass


def _on_login_page(page: Page, spec: LoginSpec) -> bool:
    return spec.logged_in_url_excludes in page.url or find_visible(page, spec.username) is not None


def is_authenticated(page: Page, cfg: Settings, spec: LoginSpec) -> bool:
    page.goto(urljoin(cfg.shifttrack_url, spec.path.lstrip("/")), wait_until="domcontentloaded")
    settle(page)
    # An authenticated SPA redirects away from the login route and shows no login form.
    return not _on_login_page(page, spec)


def ensure_authenticated(page: Page, cfg: Settings, spec: LoginSpec, step: StepLogger,
                         creds: AccountCredentials | None) -> dict:
    step("Opening ShiftTrack")
    if is_authenticated(page, cfg, spec):
        step("Existing session is still valid")
        return {"reused_session": True, "url": page.url}

    if creds is None or not creds.configured:
        raise ConfigurationError("No ShiftTrack account is configured. Add one in Settings → Accounts.")

    timeout = cfg.browser_timeout
    step("Login form detected; entering credentials")
    user, _ = resolve(page, spec.username, timeout, "username field")
    pwd, _ = resolve(page, spec.password, timeout, "password field")
    user.fill(creds.username)
    pwd.fill(creds.password)
    if spec.remember_me:
        found = find_visible(page, spec.remember_me)
        if found:
            try:
                found[0].check()
            except PlaywrightError:
                pass
    btn, _ = resolve(page, spec.submit, timeout, "sign-in button")
    btn.click()
    step("Credentials submitted; waiting for the dashboard")

    deadline = time.monotonic() + timeout / 1000
    while time.monotonic() < deadline:
        time.sleep(0.5)
        if spec.logged_in_url_excludes not in page.url and find_visible(page, spec.username) is None:
            settle(page)
            step("Authenticated")
            return {"reused_session": False, "url": page.url}
        hit = any_visible(page, spec.manual_intervention)
        if hit:
            raise ManualInterventionRequired(
                f"ShiftTrack requires human verification ({describe(hit)}). Complete it manually; "
                "automation will not try to bypass it."
            )
        if spec.error:
            err = find_visible(page, spec.error)
            if err:
                text = (err[0].inner_text() or "").strip()[:200]
                if text:
                    raise AuthenticationError(f"ShiftTrack rejected the login: {text}")
    hit = any_visible(page, spec.manual_intervention)
    if hit:
        raise ManualInterventionRequired(f"ShiftTrack requires human verification ({describe(hit)})")
    raise AuthenticationError("Login did not complete within the timeout (still on the login page)")
