from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_account, current_user
from app.automation.mapping import DEFAULT_FIELD_MAPPING
from app.core.config import get_settings
from app.core.database import get_db
from app.schemas.settings import SettingsOut, SettingsUpdate
from app.services.settings_service import SettingsService

router = APIRouter(prefix="/settings", tags=["settings"], dependencies=[Depends(current_user)])


def _hint(username: str) -> str:
    if not username:
        return ""
    if "@" in username:
        local, domain = username.split("@", 1)
        return f"{local[:2]}***@{domain}"
    return f"{username[:2]}***"


def _out(s: SettingsService) -> SettingsOut:
    cfg = s.cfg
    acc = s.accounts.get(s.account_id) if s.account_id else None
    return SettingsOut(
        account_id=str(acc.id) if acc else None,
        account_label=acc.label if acc else None,
        multi_account=s.api_mode(),
        automation_enabled=s.automation_enabled(),
        tracker_start_window=s.start_window(),
        tracker_end_window=s.end_window(),
        tracker_min_work_minutes=s.min_work_minutes(),
        tracker_break_enabled=s.break_setting(),
        tracker_break_window=s.break_window(),
        tracker_break_minutes=s.break_minutes(),
        tracker_work_days=s.work_days(),
        tracker_saturday_weeks=s.saturday_weeks(),
        tracker_skip_dates=s.skip_dates(),
        fallback_update_text=s.fallback_update_text(),
        update_pool=s.update_pool(),
        ai_consent=s.ai_consent(),
        field_mapping=s.mapping_raw(),
        field_mapping_verified=s.mapping_verified(),
        default_form_values=s.default_form_values(),
        app_env=cfg.app_env,
        timezone=cfg.app_timezone,
        shifttrack_url=cfg.shifttrack_url,
        shifttrack_username_hint=_hint(acc.username if acc else ""),
        shifttrack_configured=acc is not None,
        auto_submit_env=cfg.auto_submit,
        auto_submit_effective=s.auto_submit_effective(),
        ai_enabled_env=cfg.ai_enabled,
        ai_provider=cfg.ai_provider,
        ai_model=cfg.ai_model,
        shifttrack_mode=s.shifttrack_mode(),
        shifttrack_mode_env=cfg.shifttrack_mode,
        api_verified=s.api_verified(),
        browser_headless=cfg.browser_headless,
        browser_timeout=cfg.browser_timeout,
    )


@router.get("", response_model=SettingsOut)
def get_app_settings(db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> SettingsOut:
    return _out(SettingsService(db, get_settings(), account_id=account_id))


@router.put("", response_model=SettingsOut)
def put_app_settings(body: SettingsUpdate, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> SettingsOut:
    """Per-account keys go to the selected account; global ones (mode, AI consent, mapping) to everyone."""
    s = SettingsService(db, get_settings(), account_id=account_id)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if changes.pop("reset_field_mapping", False):
        changes["field_mapping"] = DEFAULT_FIELD_MAPPING
        changes["field_mapping_verified"] = False
    s.update(changes)
    db.commit()
    return _out(s)
