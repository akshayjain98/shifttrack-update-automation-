"""ShiftTrack operations for AutomationService, in two interchangeable backends.

BrowserBackend (Playwright, via ShiftTrackService) and ApiBackend (direct JSON API) expose the same
methods. No database access here; AutomationService owns persistence and locking.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from playwright.sync_api import Page

from app.automation.api_client import END_PATH, project_summary
from app.automation import authentication, form_detector, form_filler, navigation, submission, tracker
from app.automation.authentication import settle
from app.automation.credentials import AccountCredentials
from app.automation.errors import ConfigurationError, ElementNotFound, FormValidationError
from app.automation.form_filler import UpdateData
from app.automation.locators import resolve
from app.automation.mapping import FieldMapping
from app.core.config import Settings

StepLogger = Callable[[str], None]


class ShiftTrackService:
    def __init__(self, cfg: Settings, mapping: FieldMapping, step: StepLogger, creds: AccountCredentials | None):
        self.cfg = cfg
        self.creds = creds
        self.mapping = mapping
        self.step = step
        self.timeout = cfg.browser_timeout

    def login(self, page: Page) -> dict:
        return authentication.ensure_authenticated(page, self.cfg, self.mapping.login, self.step, self.creds)

    def inspect(self, page: Page, snapshot: Callable[[str], str]) -> dict:
        """Log in, snapshot the landing page, try the configured navigation, snapshot again."""
        result: dict[str, Any] = {}
        self.login(page)
        settle(page)
        result["after_login"] = form_detector.inspect_page(page)
        result["after_login"]["screenshot"] = snapshot("after-login")
        result["navigation_problems"] = navigation.run_steps(
            page, self.cfg.shifttrack_url, self.mapping.navigation, self.timeout, self.step, lenient=True
        )
        try:
            resolve(page, self.mapping.form_ready, min(self.timeout, 8000), "daily update form")
            result["form_found"] = True
            self.step("Configured form_ready locator matched")
        except ElementNotFound as exc:
            result["form_found"] = False
            self.step(f"Form not found with the current mapping: {exc}")
        page.wait_for_timeout(500)
        result["after_navigation"] = form_detector.inspect_page(page)
        result["after_navigation"]["screenshot"] = snapshot("after-navigation")
        return result

    def prepare_form(self, page: Page, data: UpdateData, defaults: dict[str, Any]) -> dict[str, Any]:
        """Open the form, check duplicates, fill and read back. Never submits. Caller must be logged in."""
        values = form_filler.resolve_values(self.mapping, data, defaults)
        errors = form_filler.validate_values(self.mapping, values)
        if errors:
            raise FormValidationError("; ".join(errors))
        submission.check_remote_duplicate(
            page, self.cfg.shifttrack_url, self.mapping.duplicate_check, data.update_date, self.timeout, self.step
        )
        navigation.open_update_form(page, self.cfg.shifttrack_url, self.mapping, self.timeout, self.step)
        filled = form_filler.fill_form(page, self.mapping, values, self.timeout, self.step)
        problems = form_filler.verify_form(page, self.mapping, values, self.timeout)
        if problems:
            raise FormValidationError("Form read-back mismatch: " + "; ".join(problems))
        self.step(f"Form filled and verified ({', '.join(filled)})")
        return _display(values)

    def submit(self, page: Page) -> submission.SubmissionResult:
        return submission.submit_and_verify(page, self.mapping, self.timeout, self.step)

    # ------------------------------------------------------------------ Time Tracker
    def _tracker_spec(self):  # noqa: ANN202
        if not self.mapping.tracker:
            raise ConfigurationError("The field mapping has no 'tracker' section")
        return self.mapping.tracker

    def tracker_state(self, page: Page) -> tracker.TrackerState:
        return tracker.read_state(page, self.cfg.shifttrack_url, self._tracker_spec(), self.timeout)

    def start_tracker(self, page: Page, defaults: dict[str, Any]) -> dict:
        return tracker.start_session(
            page, self.cfg.shifttrack_url, self._tracker_spec(),
            project=str(defaults.get("project") or ""),
            billing_type=str(defaults.get("billing_type") or "Non-Billable"),
            reason=str(defaults.get("non_billable_reason") or ""),
            timeout_ms=self.timeout, step=self.step,
        )


# ====================================================================== backends used by AutomationService
TRUNC = 80


def _display(values: dict[str, Any]) -> dict[str, Any]:
    return {k: (f"<{len(v)} chars>" if isinstance(v, str) and len(v) > TRUNC else v) for k, v in values.items()}


class BrowserBackend:
    """SHIFTTRACK_MODE=browser: Playwright drives the ShiftTrack web UI."""

    kind = "browser"

    def __init__(self, st: ShiftTrackService, sess: Any, screenshot: Callable[[Any, str], str], defaults: dict[str, Any]):
        self.st, self.sess, self._shot, self.defaults = st, sess, screenshot, defaults
        self.mapping = st.mapping
        self.preview: dict | None = None

    @property
    def has_tracker(self) -> bool:
        return self.mapping.tracker is not None

    def screenshot(self, label: str) -> str | None:
        return self._shot(self.sess, label)

    def login(self) -> dict:
        out = self.st.login(self.sess.page)
        self.sess.persist()
        return out

    def landing(self) -> dict:
        from urllib.parse import urlparse

        return {"url_path": urlparse(self.sess.page.url).path}

    def inspect(self) -> dict:
        return self.st.inspect(self.sess.page, self.screenshot)

    def tracker_state(self):  # noqa: ANN201
        return self.st.tracker_state(self.sess.page)

    def start_tracker(self) -> dict:
        return self.st.start_tracker(self.sess.page, self.defaults)

    def pause_tracker(self) -> dict:
        raise ConfigurationError("Pausing for a break works in API mode only (Settings -> ShiftTrack connection mode)")

    resume_tracker = pause_tracker

    def prepare(self, data: UpdateData) -> dict[str, Any]:
        return self.st.prepare_form(self.sess.page, data, self.defaults)

    def submit(self, on_send: Callable[[], None]) -> submission.SubmissionResult:
        on_send()
        return self.st.submit(self.sess.page)


class ApiBackend:
    """SHIFTTRACK_MODE=api: the same requests the ShiftTrack web app makes, sent directly."""

    kind = "api"
    has_tracker = True

    def __init__(self, client: Any, mapping: FieldMapping, defaults: dict[str, Any]):
        self.client, self.mapping, self.defaults = client, mapping, defaults
        self.preview: dict | None = None
        self._values: dict[str, Any] | None = None

    def screenshot(self, label: str) -> str | None:  # noqa: ARG002 - nothing to capture without a browser
        return None

    def login(self) -> dict:
        return self.client.login()

    def landing(self) -> dict:
        return {"mode": "api"}

    def inspect(self) -> dict:
        """API counterpart of 'Inspect form': who we are, the live tracker and the startable projects."""
        state = self.tracker_state()
        projects = [project_summary(p) for p in self.client.projects()]
        self.client.step(f"{len(projects)} project(s) can be started from the web")
        return {"mode": "api", "form_found": True, "tracker": state.as_dict(), "projects": projects,
                "default_project": self.defaults.get("project")}

    def tracker_state(self):  # noqa: ANN201
        return self.client.tracker_state()

    def start_tracker(self) -> dict:
        return self.client.start(
            project=str(self.defaults.get("project") or ""),
            billing_type=str(self.defaults.get("billing_type") or "Non-Billable"),
            reason=str(self.defaults.get("non_billable_reason") or ""),
            project_id=str(self.defaults.get("project_id") or ""),
        )

    def pause_tracker(self) -> dict:
        return self.client.pause()

    def resume_tracker(self) -> dict:
        return self.client.resume()

    def prepare(self, data: UpdateData) -> dict[str, Any]:
        """Dry run: resolve + validate the values and build the exact request. Nothing is sent."""
        values = form_filler.resolve_values(self.mapping, data, self.defaults)
        errors = form_filler.validate_values(self.mapping, values)
        if errors:
            raise FormValidationError("; ".join(errors))
        body, query = self.client.end_payload(values)
        self._values = values
        self.preview = {"method": "POST", "path": "/" + END_PATH, "query": query, "body": body}
        self.client.step("Request prepared and validated (dry run - nothing sent)")
        return _display(values)

    def submit(self, on_send: Callable[[], None]) -> submission.SubmissionResult:
        assert self._values is not None, "prepare() must run before submit()"
        return self.client.end_session(self._values, on_send=on_send)
