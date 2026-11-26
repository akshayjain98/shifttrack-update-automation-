"""Runs the mapping's navigation steps to reach the daily work-update form."""
from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urljoin

from playwright.sync_api import Page

from app.automation.authentication import settle
from app.automation.errors import AutomationError, ElementNotFound
from app.automation.locators import describe, resolve
from app.automation.mapping import FieldMapping, NavStep

StepLogger = Callable[[str], None]


def run_steps(page: Page, base_url: str, steps: list[NavStep], timeout_ms: int, step: StepLogger, *, lenient: bool = False) -> list[str]:
    problems: list[str] = []
    for i, s in enumerate(steps, 1):
        try:
            if s.action == "goto":
                assert s.path
                step(f"Navigate to {s.path}")
                page.goto(urljoin(base_url, s.path.lstrip("/")), wait_until="domcontentloaded")
                settle(page)
            elif s.action == "click":
                assert s.locator
                loc, spec = resolve(page, s.locator, timeout_ms, f"navigation target #{i}")
                step(f"Click {describe(spec)}")
                loc.click()
                settle(page, 4000)
            elif s.action == "wait_for":
                assert s.locator
                resolve(page, s.locator, timeout_ms, f"navigation wait target #{i}")
            elif s.action == "wait_ms":
                page.wait_for_timeout(s.ms or 0)
        except (AutomationError, Exception) as exc:  # noqa: BLE001 - re-raised below unless lenient/optional
            msg = f"Navigation step {i} ({s.action}) failed: {exc}"
            if s.optional or lenient:
                step(msg)
                problems.append(msg)
                continue
            raise ElementNotFound(msg) from exc
    return problems


def open_update_form(page: Page, base_url: str, mapping: FieldMapping, timeout_ms: int, step: StepLogger) -> None:
    run_steps(page, base_url, mapping.navigation, timeout_ms, step)
    resolve(page, mapping.form_ready, timeout_ms, "daily update form")
    step("Daily update form is open")
