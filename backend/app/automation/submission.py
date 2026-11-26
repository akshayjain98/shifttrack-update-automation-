"""Clicks submit and decides - from evidence, not from the click - whether the update was accepted."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, Response

from app.automation.errors import DuplicateSubmissionError, FormValidationError
from app.automation.locators import find_visible, resolve
from app.automation.mapping import DuplicateCheckSpec, FieldMapping
from app.automation.navigation import run_steps

StepLogger = Callable[[str], None]


@dataclass
class SubmissionResult:
    outcome: str  # "success" | "failed" | "uncertain"
    clicked: bool
    evidence: dict = field(default_factory=dict)
    message: str = ""


def check_remote_duplicate(page: Page, base_url: str, spec: DuplicateCheckSpec, d: date, timeout: int, step: StepLogger) -> None:
    if not spec.enabled or not spec.locator:
        return
    run_steps(page, base_url, spec.navigate, timeout, step)
    needle = spec.contains_template.format(date=d)
    found = find_visible(page, spec.locator)
    if found and needle.lower() in (found[0].inner_text() or "").lower():
        raise DuplicateSubmissionError(f"ShiftTrack already shows an update for {needle}")
    step(f"No existing ShiftTrack entry found for {needle}")


def submit_and_verify(page: Page, mapping: FieldMapping, timeout: int, step: StepLogger) -> SubmissionResult:
    spec = mapping.success
    btn, _ = resolve(page, mapping.submit, timeout, "submit button")
    if btn.is_disabled():
        raise FormValidationError("The submit button is disabled - ShiftTrack considers the form invalid")

    methods = {m.upper() for m in spec.response_methods}
    responses: list[dict] = []

    def on_response(r: Response) -> None:
        if spec.response_url_contains and spec.response_url_contains in r.url and r.request.method.upper() in methods:
            responses.append({"status": r.status, "method": r.request.method, "path": r.url.split("?")[0][-120:]})

    writes: list[str] = []  # every non-GET request made after the click

    def on_request(r) -> None:  # noqa: ANN001
        if r.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
            writes.append(f"{r.method} {r.url.split('?')[0][-120:]}")

    page.on("response", on_response)
    page.on("request", on_request)
    try:
        btn.click()
        step("Submit clicked; waiting for confirmation from ShiftTrack")
        seen_text: str | None = None
        error_text: str | None = None
        start = time.monotonic()
        deadline = start + timeout / 1000
        response_at: float | None = None
        while time.monotonic() < deadline:
            page.wait_for_timeout(250)
            if seen_text is None:
                for t in spec.text_any:
                    try:
                        if page.get_by_text(t, exact=False).first.is_visible():
                            seen_text = t
                            break
                    except PlaywrightError:
                        pass
            if responses and response_at is None:
                response_at = time.monotonic()
            if not responses and spec.error_locator:
                err = find_visible(page, spec.error_locator)
                if err:
                    error_text = (err[0].inner_text() or "").strip()[:200] or "validation error shown"
            # Enough evidence: response + (text or 3s grace), or text alone after 3s with no response expected
            if response_at and (seen_text or time.monotonic() - response_at > 3):
                break
            if seen_text and not spec.response_url_contains:
                break
            if error_text and not responses and time.monotonic() - start > 4:
                break
    finally:
        page.remove_listener("response", on_response)
        page.remove_listener("request", on_request)

    evidence = {"responses": responses, "write_requests": writes[:20], "success_text": seen_text, "error_text": error_text}
    ok = [r for r in responses if 200 <= r["status"] < 300]
    bad = [r for r in responses if r["status"] >= 400]
    if ok:
        return SubmissionResult("success", True, evidence, f"ShiftTrack accepted the update (HTTP {ok[-1]['status']})")
    if bad:
        return SubmissionResult("failed", True, evidence, f"ShiftTrack rejected the update (HTTP {bad[-1]['status']})")
    if seen_text:
        return SubmissionResult("success", True, evidence, f"Confirmation shown: '{seen_text}'")
    if error_text and not writes:
        # The page showed an error and made no write request at all: provably nothing was submitted.
        return SubmissionResult("failed", True, evidence, f"Form error after submit, nothing was sent: {error_text}")
    return SubmissionResult(
        "uncertain", True, evidence,
        "No confirmation and no server response observed - check ShiftTrack manually before retrying",
    )
