from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class SettingsOut(BaseModel):
    # the ShiftTrack account these settings belong to (per-account keys); None before one exists
    account_id: str | None = None
    account_label: str | None = None
    multi_account: bool = False   # True in API mode: several accounts can be automated
    # editable
    automation_enabled: bool
    tracker_start_window: str
    tracker_end_window: str
    tracker_min_work_minutes: int
    tracker_break_enabled: bool = False
    tracker_break_window: str = ""
    tracker_break_minutes: int = 30
    tracker_work_days: list[int]
    tracker_saturday_weeks: list[int]
    tracker_skip_dates: list[str]
    fallback_update_text: str
    update_pool: list[str]
    ai_consent: bool
    field_mapping: dict
    field_mapping_verified: bool
    default_form_values: dict[str, str]
    # read-only, from .env (no secrets)
    app_env: str
    timezone: str
    shifttrack_url: str
    shifttrack_username_hint: str
    shifttrack_configured: bool
    auto_submit_env: bool
    auto_submit_effective: bool
    ai_enabled_env: bool
    ai_provider: str
    ai_model: str
    shifttrack_mode: str = "api"        # effective (dashboard choice, else .env)
    shifttrack_mode_env: str = "api"    # SHIFTTRACK_MODE from .env (the default)
    api_verified: bool = False
    browser_headless: bool
    browser_timeout: int


class SettingsUpdate(BaseModel):
    automation_enabled: bool | None = None
    tracker_start_window: str | None = Field(default=None, max_length=20)
    tracker_end_window: str | None = Field(default=None, max_length=20)
    tracker_min_work_minutes: int | None = None
    tracker_break_enabled: bool | None = None
    tracker_break_window: str | None = Field(default=None, max_length=20)
    tracker_break_minutes: int | None = None
    tracker_work_days: list[int] | None = None
    tracker_saturday_weeks: list[int] | None = None
    tracker_skip_dates: list[str] | None = Field(default=None, max_length=400)
    fallback_update_text: str | None = Field(default=None, max_length=2000)
    update_pool: list[str] | None = Field(default=None, max_length=300)
    ai_consent: bool | None = None
    field_mapping: dict[str, Any] | None = None
    field_mapping_verified: bool | None = None
    default_form_values: dict[str, Any] | None = None
    shifttrack_mode: Literal["api", "browser"] | None = None
    reset_field_mapping: bool = False


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    id: str
    username: str


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)
