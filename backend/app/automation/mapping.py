"""Configurable description of the ShiftTrack login + work-update form.

The automation never hardcodes selectors in code paths: everything comes from a FieldMapping,
stored in application_settings (key ``field_mapping``) and editable from the dashboard.

Provenance of the defaults below (verified on the live site, 2026-11-26)
------------------------------------------------------------------------
* Login: ``input#email`` / ``input#password`` / "Keep me signed in" / "Sign In".
* The employee daily update is the header **Time Tracker** drawer (timer icon
  ``.mob-drawer-toggle``) -> Stop (``.stop--btn``) -> **End Session** form with
  "Work Update (min 50 chars)" + "Client Chat" (+ "Billable Hours" for billable sessions) -> Submit.
  Submitting ends the tracker session (clock-out). API: POST /v2/work-update/web-tracker-update.
* Start: drawer -> Play (``.play--btn``) -> Project select, Billable / Non-Billable buttons,
  optional "Reason for Non-Billable" -> "Start Tracker". API: POST /v2/work-update/web-tracker.
* Live state: GET /v2/work-update/web-tracker (isRunning, isPaused, startTime, trackerData.totalTime).
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.utils.validators import validate_relative_path


class LocatorSpec(BaseModel):
    """One way of finding an element. Exactly one strategy should be set."""

    css: str | None = None
    role: str | None = None
    name: str | None = None          # accessible name, used with role
    label: str | None = None
    placeholder: str | None = None
    text: str | None = None
    title: str | None = None
    exact: bool = False
    nth: int | None = None

    @model_validator(mode="after")
    def _one_strategy(self) -> "LocatorSpec":
        strategies = [self.css, self.role, self.label, self.placeholder, self.text, self.title]
        if sum(1 for s in strategies if s) != 1:
            raise ValueError("A locator needs exactly one of css, role, label, placeholder, text, title")
        return self


class Locator(BaseModel):
    """Ordered list of candidate locators; the first visible one wins."""

    candidates: list[LocatorSpec] = Field(min_length=1)


class NavStep(BaseModel):
    action: Literal["goto", "click", "wait_for", "wait_ms"]
    path: str | None = None
    locator: Locator | None = None
    ms: int | None = Field(default=None, ge=0, le=30000)
    optional: bool = False

    @model_validator(mode="after")
    def _check(self) -> "NavStep":
        if self.action == "goto":
            if not self.path:
                raise ValueError("goto step requires 'path'")
            validate_relative_path(self.path)
        if self.action in ("click", "wait_for") and not self.locator:
            raise ValueError(f"{self.action} step requires 'locator'")
        if self.action == "wait_ms" and self.ms is None:
            raise ValueError("wait_ms step requires 'ms'")
        return self


class Condition(BaseModel):
    field: str
    equals: str


FieldType = Literal["text", "textarea", "select", "mui_select", "autocomplete", "radio", "checkbox", "date"]
ValueSource = Literal["content", "date", "form_value", "literal"]


class FieldSpec(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    type: FieldType
    locator: Locator | None = None       # not needed for radio (located by option name)
    scope: Locator | None = None         # optional container to search radios / options in
    source: ValueSource
    value_key: str | None = None         # for source=form_value
    value: Any = None                    # for source=literal
    default: Any = None
    format: str = "%Y-%m-%d"             # for source=date
    required: bool = False
    min_length: int | None = None
    when: Condition | None = None
    date_mode: Literal["fill", "verify", "skip"] = "fill"  # MUI pickers are often read-only
    skip_if_empty: bool = True
    if_visible: bool = False              # only fill when the control is present (e.g. Billable Hours)
    match: Literal["exact", "contains"] = "exact"  # option matching for selects

    @model_validator(mode="after")
    def _check(self) -> "FieldSpec":
        if self.type != "radio" and self.locator is None:
            raise ValueError(f"field '{self.key}': locator is required for type {self.type}")
        if self.source == "form_value" and not self.value_key:
            raise ValueError(f"field '{self.key}': value_key is required for source=form_value")
        return self


class LoginSpec(BaseModel):
    path: str = "/login"
    username: Locator
    password: Locator
    remember_me: Locator | None = None
    submit: Locator
    logged_in_url_excludes: str = "/login"
    error: Locator | None = None
    # If any of these is visible after submitting credentials we stop and ask for a human.
    manual_intervention: list[LocatorSpec] = Field(default_factory=list)


class SuccessSpec(BaseModel):
    response_url_contains: str | None = "/work-update"
    response_methods: list[str] = Field(default_factory=lambda: ["POST", "PUT", "PATCH"])
    text_any: list[str] = Field(default_factory=list)
    error_locator: Locator | None = None


class DuplicateCheckSpec(BaseModel):
    enabled: bool = False
    navigate: list[NavStep] = Field(default_factory=list)
    locator: Locator | None = None
    # Python format string; receives `date` (datetime.date). Duplicate if the located element contains it.
    contains_template: str = "{date:%d %b %Y}"


class TrackerSpec(BaseModel):
    """ShiftTrack web Time Tracker (start / live state)."""

    status_path_suffix: str = "/work-update/web-tracker"   # GET -> live tracker state
    start_path_suffix: str = "/work-update/web-tracker"    # POST -> start session
    open_drawer: Locator
    start_button: Locator
    project_select: Locator
    action_area: Locator
    reason: Locator
    confirm_start: Locator
    finished_statuses: list[str] = Field(default_factory=lambda: ["COMPLETED", "PARTIAL-DAY"])


class FieldMapping(BaseModel):
    version: int = 2
    login: LoginSpec
    navigation: list[NavStep] = Field(default_factory=list)
    form_ready: Locator
    fields: list[FieldSpec]
    submit: Locator
    success: SuccessSpec = Field(default_factory=SuccessSpec)
    duplicate_check: DuplicateCheckSpec = Field(default_factory=DuplicateCheckSpec)
    tracker: TrackerSpec | None = None
    notes: str = ""

    @field_validator("fields")
    @classmethod
    def _unique(cls, v: list[FieldSpec]) -> list[FieldSpec]:
        keys = [f.key for f in v]
        if len(keys) != len(set(keys)):
            raise ValueError("field keys must be unique")
        return v

    def content_min_length(self) -> int:
        return max((f.min_length or 0 for f in self.fields if f.source == "content"), default=0)


def _loc(*cands: dict) -> dict:
    return {"candidates": list(cands)}


_AREA = ".drawer-action-area"

DEFAULT_FIELD_MAPPING: dict = {
    "version": 2,
    "notes": (
        "Verified on the live ShiftTrack site: header Time Tracker drawer -> Stop -> End Session form. "
        "Submitting ends the tracker session."
    ),
    "login": {
        "path": "/login",
        "username": _loc({"css": "input#email"}, {"label": "Email or Employee ID"}),
        "password": _loc({"css": "input#password"}, {"label": "Password"}),
        "remember_me": _loc({"label": "Keep me signed in"}),
        "submit": _loc({"role": "button", "name": "Sign In"}, {"css": "form button[type=submit]"}),
        "logged_in_url_excludes": "/login",
        "error": _loc({"css": "[role=alert]"}, {"css": ".MuiAlert-message"}),
        "manual_intervention": [
            {"css": "iframe[src*='captcha']"},
            {"css": "iframe[title*='challenge' i]"},
            {"css": "input[autocomplete='one-time-code']"},
            {"text": "verification code"},
        ],
    },
    "navigation": [
        {"action": "goto", "path": "/"},
        {"action": "wait_ms", "ms": 1500},
        {"action": "click", "locator": _loc({"css": ".mob-drawer-toggle"})},
        {"action": "wait_for", "locator": _loc({"css": ".tracker-drawer"})},
        {"action": "click", "locator": _loc({"css": ".tracker-drawer .stop--btn:not([disabled])"})},
    ],
    "form_ready": _loc({"css": f"{_AREA} textarea[id]"}, {"label": "Work Update (min 50 chars)"}),
    "fields": [
        {
            "key": "update",
            "type": "textarea",
            "locator": _loc({"label": "Work Update (min 50 chars)"}, {"css": f"{_AREA} textarea[id] >> nth=0"}),
            "source": "content",
            "required": True,
            "min_length": 50,
        },
        {
            "key": "hours",
            "type": "text",
            "locator": _loc({"label": "Billable Hours"}),
            "source": "form_value",
            "value_key": "hours",
            "default": "",
            "if_visible": True,
        },
        {
            "key": "client_chat",
            "type": "textarea",
            "locator": _loc({"label": "Client Chat"}),
            "source": "form_value",
            "value_key": "client_chat",
            "default": "",
        },
    ],
    "submit": _loc({"css": f"{_AREA} button:has-text('Submit')"}),
    "success": {
        "response_url_contains": "/work-update/web-tracker-update",
        "response_methods": ["POST", "PUT", "PATCH"],
        "text_any": [],
        "error_locator": _loc({"css": f"{_AREA} .Mui-error"}),
    },
    "duplicate_check": {"enabled": False, "navigate": [], "locator": None, "contains_template": "{date:%d %b %Y}"},
    "tracker": {
        "status_path_suffix": "/work-update/web-tracker",
        "start_path_suffix": "/work-update/web-tracker",
        "open_drawer": _loc({"css": ".mob-drawer-toggle"}),
        "start_button": _loc({"css": ".tracker-drawer .play--btn"}),
        "project_select": _loc({"css": f"{_AREA} [role=combobox]"}),
        "action_area": _loc({"css": _AREA}),
        "reason": _loc({"label": "Reason for Non-Billable"}),
        "confirm_start": _loc({"css": f"{_AREA} button:has-text('Start Tracker')"}),
        "finished_statuses": ["COMPLETED", "PARTIAL-DAY"],
    },
}

DEFAULT_FORM_VALUES: dict[str, str] = {
    # Picked per account from the synced project list (Settings -> ShiftTrack accounts -> Sync).
    # "project" is matched as "contains" against the tracker's project list; "project_id" (API mode)
    # pins the exact project picked from the list.
    "project": "",
    "project_id": "",
    "billing_type": "Non-Billable",
    "non_billable_reason": "",
    "hours": "",
    "client_chat": "",
}


def parse_mapping(raw: dict) -> FieldMapping:
    return FieldMapping.model_validate(raw)
