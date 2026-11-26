"""Browser-level ShiftTrack operations composed from the automation modules.

Pure Playwright work - no database access. AutomationService owns persistence and locking.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from playwright.sync_api import Page

from app.automation import authentication, form_detector, form_filler, navigation, submission, tracker
from app.automation.authentication import settle
from app.automation.errors import ConfigurationError, ElementNotFound, FormValidationError
from app.automation.form_filler import UpdateData
from app.automation.locators import resolve
from app.automation.mapping import FieldMapping
from app.core.config import Settings

StepLogger = Callable[[str], None]


class ShiftTrackService:
    def __init__(self, cfg: Settings, mapping: FieldMapping, step: StepLogger):
        self.cfg = cfg
        self.mapping = mapping
        self.step = step
        self.timeout = cfg.browser_timeout

    def login(self, page: Page) -> dict:
        return authentication.ensure_authenticated(page, self.cfg, self.mapping.login, self.step)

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
        return {k: (f"<{len(v)} chars>" if isinstance(v, str) and len(v) > 80 else v) for k, v in values.items()}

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
