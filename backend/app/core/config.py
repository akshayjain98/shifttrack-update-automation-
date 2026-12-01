"""Application configuration loaded from environment variables / .env and validated at startup."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PLACEHOLDER_SECRETS = {"", "CHANGE_ME", "changeme", "secret"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # Application
    app_env: Literal["development", "production", "test"] = "production"
    app_secret_key: SecretStr
    app_timezone: str = "Asia/Kolkata"
    data_dir: Path = Path("/data")

    # Dashboard auth
    admin_username: str = "admin"
    admin_password: SecretStr = SecretStr("")
    cookie_secure: bool = False
    session_ttl_minutes: int = Field(default=720, ge=5, le=60 * 24 * 30)

    # API
    cors_origins: str = "http://localhost:3000"

    # ShiftTrack
    shifttrack_url: str = "https://shifttrack.in/"
    shifttrack_username: str = ""
    shifttrack_password: SecretStr = SecretStr("")
    # "api": talk to ShiftTrack's JSON API directly (no browser). "browser": drive the UI with Playwright.
    shifttrack_mode: Literal["api", "browser"] = "api"
    # Static key the ShiftTrack web app sends on its tracker requests (public, from its JS bundle).
    shifttrack_api_key: SecretStr = SecretStr("19omsairaam21")

    # Browser
    browser_headless: bool = True
    browser_timeout: int = Field(default=30000, ge=1000, le=300000)

    # Automation
    auto_submit: bool = False
    tracker_start_window: str = "09:50-10:00"
    tracker_end_window: str = "18:00-18:30"
    tracker_min_work_minutes: int = Field(default=510, ge=0, le=16 * 60)
    tracker_break_window: str = "13:30-13:45"
    tracker_break_minutes: int = Field(default=30, ge=25, le=60)

    # Database
    database_url: str

    # AI
    ai_enabled: bool = False
    ai_provider: str = ""
    ai_api_key: SecretStr = SecretStr("")
    ai_model: str = ""
    ai_base_url: str = ""

    log_level: str = "INFO"

    # ------------------------------------------------------------------ validators
    @field_validator("app_timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except ZoneInfoNotFoundError as exc:  # pragma: no cover - trivial
            raise ValueError(f"Unknown timezone: {v}") from exc
        return v

    @field_validator("tracker_start_window", "tracker_end_window", "tracker_break_window")
    @classmethod
    def _window(cls, v: str) -> str:
        from app.utils.validators import validate_window

        return validate_window(v)

    @field_validator("shifttrack_url")
    @classmethod
    def _url(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError("SHIFTTRACK_URL must start with http:// or https://")
        return v if v.endswith("/") else v + "/"

    @field_validator("ai_provider")
    @classmethod
    def _provider(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in {"", "anthropic", "openai"}:
            raise ValueError("AI_PROVIDER must be 'anthropic' or 'openai' (OpenAI-compatible)")
        return v

    @model_validator(mode="after")
    def _cross_checks(self) -> "Settings":
        secret = self.app_secret_key.get_secret_value()
        if self.app_env == "production":
            if secret in PLACEHOLDER_SECRETS or len(secret) < 32:
                raise ValueError(
                    "APP_SECRET_KEY must be set to a random value of at least 32 characters "
                    "(python3 -c \"import secrets; print(secrets.token_urlsafe(48))\")"
                )
        if self.ai_enabled and (not self.ai_provider or not self.ai_model):
            raise ValueError("AI_ENABLED=true requires AI_PROVIDER and AI_MODEL")
        if self.ai_enabled and self.ai_provider == "anthropic" and not self.ai_api_key.get_secret_value():
            raise ValueError("AI_PROVIDER=anthropic requires AI_API_KEY")
        return self

    # ------------------------------------------------------------------ helpers
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.app_timezone)

    @property
    def shifttrack_configured(self) -> bool:
        return bool(self.shifttrack_username and self.shifttrack_password.get_secret_value())

    @property
    def screenshots_dir(self) -> Path:
        return self.data_dir / "screenshots"

    @property
    def api_mode(self) -> bool:
        return self.shifttrack_mode == "api"

    @property
    def browser_dir(self) -> Path:
        return self.data_dir / "browser"

    def secret_values(self) -> list[str]:
        """Values that must never appear in logs."""
        vals = [
            self.app_secret_key.get_secret_value(),
            self.shifttrack_password.get_secret_value(),
            self.shifttrack_api_key.get_secret_value(),
            self.ai_api_key.get_secret_value(),
            self.admin_password.get_secret_value(),
        ]
        return [v for v in vals if v and len(v) >= 4]


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
