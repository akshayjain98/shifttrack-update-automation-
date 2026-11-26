"""Inspects the live DOM so the field mapping can be built from what ShiftTrack actually renders."""
from __future__ import annotations

import re

from playwright.sync_api import Page

_INSPECT_JS = r"""
() => {
  const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const txt = s => (s || '').replace(/\s+/g, ' ').trim();
  const labelOf = e => {
    if (e.labels && e.labels.length) return txt([...e.labels].map(l => l.innerText).join(' | '));
    if (e.getAttribute('aria-label')) return txt(e.getAttribute('aria-label'));
    const lb = e.getAttribute('aria-labelledby');
    if (lb) return txt(lb.split(/\s+/).map(id => (document.getElementById(id) || {}).innerText || '').join(' '));
    const fc = e.closest('.MuiFormControl-root, .MuiTextField-root, .MuiFormControlLabel-root, fieldset');
    if (fc) { const l = fc.querySelector('label, legend'); if (l) return txt(l.innerText); }
    return '';
  };
  const cssOf = e => {
    if (e.id) return '#' + CSS.escape(e.id);
    if (e.name) return `${e.tagName.toLowerCase()}[name="${e.name}"]`;
    return null;
  };
  const controls = [...document.querySelectorAll(
    'input, textarea, select, [role=combobox], [role=radiogroup], [role=listbox], [contenteditable=true]'
  )].filter(e => e.type !== 'hidden').map(e => ({
    tag: e.tagName.toLowerCase(), type: e.type || null, id: e.id || null, name: e.name || null,
    role: e.getAttribute('role'), label: labelOf(e), placeholder: e.getAttribute('placeholder'),
    required: !!e.required || e.getAttribute('aria-required') === 'true',
    disabled: !!e.disabled || e.getAttribute('aria-disabled') === 'true',
    visible: vis(e), css: cssOf(e),
    checked: (e.type === 'radio' || e.type === 'checkbox') ? e.checked : undefined,
    radio_value: e.type === 'radio' ? e.value : undefined,
    has_value: (e.type !== 'radio' && e.type !== 'checkbox' && e.type !== 'password') ? !!e.value : undefined,
    options: e.tagName === 'SELECT' ? [...e.options].map(o => txt(o.text)).slice(0, 60) : undefined,
    in_dialog: !!e.closest('[role=dialog]'),
  }));
  const buttons = [...document.querySelectorAll('button, [role=button], a[href], [role=menuitem], [role=tab]')]
    .filter(vis).map(e => ({
      tag: e.tagName.toLowerCase(), role: e.getAttribute('role'), text: txt(e.innerText).slice(0, 80),
      title: e.getAttribute('title') || e.getAttribute('aria-label') || null,
      href: e.getAttribute('href'), type: e.getAttribute('type'), in_dialog: !!e.closest('[role=dialog]'),
    })).slice(0, 200);
  const headings = [...document.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=dialog] h2')]
    .filter(vis).map(e => txt(e.innerText).slice(0, 100)).filter(Boolean).slice(0, 50);
  return { url: location.href, title: document.title, headings, controls, buttons,
           dialogs: document.querySelectorAll('[role=dialog]').length };
}
"""

_UPDATE_HINT = re.compile(r"work ?update|daily ?update|add update|status update|eod|end of day|timesheet|report", re.I)


def inspect_page(page: Page) -> dict:
    data = page.evaluate(_INSPECT_JS)
    data["update_navigation_candidates"] = [
        b for b in data.get("buttons", []) if _UPDATE_HINT.search(f"{b.get('text') or ''} {b.get('title') or ''} {b.get('href') or ''}")
    ]
    data["suggested_fields"] = suggest_fields(data.get("controls", []))
    return data


def suggest_fields(controls: list[dict]) -> list[dict]:
    """Heuristic mapping suggestions shown next to the inspection result (never applied automatically)."""
    out: list[dict] = []
    radios: dict[str, list[str]] = {}
    for c in controls:
        if not c.get("visible") and c.get("type") != "radio":
            continue
        label = (c.get("label") or c.get("placeholder") or "").strip()
        css = c.get("css")
        if c.get("type") == "radio":
            radios.setdefault(c.get("name") or "radio", []).append(label or c.get("radio_value") or "")
            continue
        if c["tag"] == "textarea" or c.get("role") == "textbox":
            kind = "textarea"
        elif c["tag"] == "select":
            kind = "select"
        elif c.get("role") == "combobox":
            kind = "autocomplete" if c["tag"] == "input" else "mui_select"
        elif c.get("type") == "checkbox":
            kind = "checkbox"
        elif c.get("type") == "date":
            kind = "date"
        else:
            kind = "text"
        loc = {"css": css} if css else ({"label": label} if label else None)
        if not loc:
            continue
        guess = "content" if kind == "textarea" and re.search(r"update|work|description|summary", label, re.I) else "form_value"
        out.append({"label": label, "type": kind, "locator": {"candidates": [loc]}, "source_guess": guess,
                    "required": c.get("required", False), "disabled": c.get("disabled", False)})
    for name, opts in radios.items():
        out.append({"label": name, "type": "radio", "options": opts, "source_guess": "form_value"})
    return out
