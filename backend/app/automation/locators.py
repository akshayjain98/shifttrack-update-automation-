"""Resolve mapping Locator specs to Playwright locators (first visible candidate wins)."""
from __future__ import annotations

import time
from typing import Union

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator as PWLocator
from playwright.sync_api import Page

from app.automation.errors import ElementNotFound
from app.automation.mapping import Locator, LocatorSpec

Scope = Union[Page, PWLocator]


def build(scope: Scope, spec: LocatorSpec) -> PWLocator:
    if spec.css:
        loc = scope.locator(spec.css)
    elif spec.role:
        loc = scope.get_by_role(spec.role, name=spec.name, exact=spec.exact) if spec.name else scope.get_by_role(spec.role)  # type: ignore[arg-type]
    elif spec.label:
        loc = scope.get_by_label(spec.label, exact=spec.exact)
    elif spec.placeholder:
        loc = scope.get_by_placeholder(spec.placeholder, exact=spec.exact)
    elif spec.text:
        loc = scope.get_by_text(spec.text, exact=spec.exact)
    else:
        loc = scope.get_by_title(spec.title or "", exact=spec.exact)
    return loc.nth(spec.nth) if spec.nth is not None else loc.first


def describe(spec: LocatorSpec) -> str:
    d = spec.model_dump(exclude_none=True, exclude_defaults=True)
    return ", ".join(f"{k}={v!r}" for k, v in d.items())


def find_visible(scope: Scope, locator: Locator) -> tuple[PWLocator, LocatorSpec] | None:
    for spec in locator.candidates:
        loc = build(scope, spec)
        try:
            if loc.is_visible():
                return loc, spec
        except PlaywrightError:
            continue
    return None


def resolve(scope: Scope, locator: Locator, timeout_ms: int, what: str = "element") -> tuple[PWLocator, LocatorSpec]:
    deadline = time.monotonic() + timeout_ms / 1000
    while True:
        found = find_visible(scope, locator)
        if found:
            return found
        if time.monotonic() >= deadline:
            tried = "; ".join(describe(c) for c in locator.candidates)
            raise ElementNotFound(f"Could not find {what} (tried: {tried})")
        time.sleep(0.25)


def any_visible(scope: Scope, specs: list[LocatorSpec]) -> LocatorSpec | None:
    for spec in specs:
        try:
            if build(scope, spec).is_visible():
                return spec
        except PlaywrightError:
            continue
    return None
