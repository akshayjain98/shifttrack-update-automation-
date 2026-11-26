"""Fills the work-update form according to the field mapping, then reads the values back."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from app.automation.errors import ElementNotFound, FormValidationError
from app.automation.locators import find_visible, resolve
from app.automation.mapping import FieldMapping, FieldSpec

StepLogger = Callable[[str], None]


@dataclass
class UpdateData:
    update_date: date
    content: str
    form_values: dict[str, Any]


def resolve_values(mapping: FieldMapping, data: UpdateData, defaults: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for f in mapping.fields:
        if f.source == "content":
            v: Any = data.content
        elif f.source == "date":
            v = data.update_date.strftime(f.format)
        elif f.source == "form_value":
            v = data.form_values.get(f.value_key or "")
            if v in (None, ""):
                v = defaults.get(f.value_key or "")
            if v in (None, ""):
                v = f.default
        else:
            v = f.value
        values[f.key] = v.strip() if isinstance(v, str) else v
    return values


def active_fields(mapping: FieldMapping, values: dict[str, Any]) -> list[FieldSpec]:
    out = []
    for f in mapping.fields:
        if f.when and str(values.get(f.when.field) or "") != f.when.equals:
            continue
        out.append(f)
    return out


def validate_values(mapping: FieldMapping, values: dict[str, Any]) -> list[str]:
    """Pre-browser validation of required fields and minimum lengths."""
    errors = []
    for f in active_fields(mapping, values):
        v = values.get(f.key)
        empty = v is None or (isinstance(v, str) and not v.strip())
        if f.required and empty:
            errors.append(f"'{f.key}' is required but has no value (set it on the update or in Settings → default form values)")
        if f.min_length and isinstance(v, str) and len(v) < f.min_length:
            errors.append(f"'{f.key}' must be at least {f.min_length} characters (currently {len(v)})")
    return errors


def _norm(s: str) -> str:
    return " ".join((s or "").split())


def _fill_one(page: Page, f: FieldSpec, value: Any, timeout: int, step: StepLogger) -> None:
    sval = "" if value is None else str(value)
    if f.type == "radio":
        scope = page
        if f.scope:
            scope = resolve(page, f.scope, timeout, f"{f.key} group")[0]  # type: ignore[assignment]
        radio = scope.get_by_role("radio", name=sval, exact=True).first
        try:
            radio.check(timeout=timeout)
        except PlaywrightError:
            scope.get_by_label(sval, exact=True).first.click(timeout=timeout)
        step(f"Selected {f.key} = {sval}")
        return

    assert f.locator
    if f.if_visible:
        found = find_visible(page, f.locator)
        if not found:
            step(f"Skipped {f.key} (not shown on this form)")
            return
        el = found[0]
    else:
        el, _ = resolve(page, f.locator, timeout, f"field '{f.key}'")
    if f.type in ("text", "textarea"):
        el.fill(sval)
    elif f.type == "select":
        el.select_option(label=sval)
    elif f.type == "checkbox":
        el.set_checked(sval.lower() in {"1", "true", "yes", "on", "checked"})
    elif f.type == "mui_select":
        el.click()
        opt = page.get_by_role("option", name=sval, exact=f.match == "exact").first
        try:
            opt.wait_for(state="visible", timeout=min(timeout, 8000))
        except PlaywrightError:
            opt = page.get_by_role("option", name=sval).first
            try:
                opt.wait_for(state="visible", timeout=3000)
            except PlaywrightError as exc:
                page.keyboard.press("Escape")
                raise FormValidationError(f"Option '{sval}' not available for '{f.key}'") from exc
        opt.click()
    elif f.type == "autocomplete":
        el.fill(sval)
        opt = page.get_by_role("option", name=sval).first
        try:
            opt.wait_for(state="visible", timeout=min(timeout, 8000))
        except PlaywrightError as exc:
            raise FormValidationError(f"No autocomplete option '{sval}' for '{f.key}'") from exc
        opt.click()
    elif f.type == "date":
        if f.date_mode == "fill":
            el.fill(sval)
        elif f.date_mode == "verify":
            current = el.input_value() if el.evaluate("e => 'value' in e") else el.inner_text()
            if _norm(current) != _norm(sval):
                raise FormValidationError(f"Date on the form is '{current}', expected '{sval}'")
            step(f"Verified date {sval}")
            return
        else:
            return
    step(f"Filled {f.key}" + (f" = {sval}" if f.source != "content" else f" ({len(sval)} chars)"))


def fill_form(page: Page, mapping: FieldMapping, values: dict[str, Any], timeout: int, step: StepLogger) -> list[str]:
    errors = validate_values(mapping, values)
    if errors:
        raise FormValidationError("; ".join(errors))
    filled = []
    for f in active_fields(mapping, values):
        v = values.get(f.key)
        if (v is None or v == "") and not f.required and f.skip_if_empty:
            continue
        _fill_one(page, f, v, timeout, step)
        filled.append(f.key)
        # Re-evaluating 'when' conditions may reveal new fields (e.g. work type → project/skill)
        page.wait_for_timeout(150)
    return filled


def verify_form(page: Page, mapping: FieldMapping, values: dict[str, Any], timeout: int) -> list[str]:
    """Read back what is actually in the form. Returns a list of mismatches (empty = OK)."""
    problems = []
    for f in active_fields(mapping, values):
        v = values.get(f.key)
        if v in (None, "") and not f.required:
            continue
        sval = str(v)
        try:
            if f.type == "radio":
                scope = resolve(page, f.scope, timeout, f.key)[0] if f.scope else page
                if not scope.get_by_role("radio", name=sval, exact=True).first.is_checked():
                    problems.append(f"{f.key}: '{sval}' is not selected")
                continue
            assert f.locator
            if f.if_visible and not find_visible(page, f.locator):
                continue
            el, _ = resolve(page, f.locator, 3000, f"field '{f.key}'")
            if f.type in ("text", "textarea", "autocomplete"):
                actual = el.input_value()
                if _norm(actual) != _norm(sval):
                    problems.append(f"{f.key}: form shows '{actual[:60]}', expected '{sval[:60]}'")
            elif f.type == "select":
                actual = el.evaluate("e => e.options[e.selectedIndex] ? e.options[e.selectedIndex].text : ''")
                if _norm(actual) != _norm(sval):
                    problems.append(f"{f.key}: selected '{actual}', expected '{sval}'")
            elif f.type == "mui_select":
                if _norm(sval) not in _norm(el.inner_text()):
                    problems.append(f"{f.key}: selection does not show '{sval}'")
            elif f.type == "checkbox":
                want = sval.lower() in {"1", "true", "yes", "on", "checked"}
                if el.is_checked() != want:
                    problems.append(f"{f.key}: checkbox state mismatch")
        except (ElementNotFound, PlaywrightError) as exc:
            problems.append(f"{f.key}: could not verify ({exc})")
    return problems
