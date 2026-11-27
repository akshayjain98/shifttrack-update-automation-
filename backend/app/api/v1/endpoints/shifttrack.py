"""ShiftTrack connection information (never exposes credentials or cookies)."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_account, current_user
from app.api.v1.endpoints.automation import login as automation_login
from app.api.v1.endpoints.settings import _hint
from app.automation.api_client import api_token_store
from app.automation.session_manager import SessionManager
from app.repositories.account_repository import AccountRepository
from app.services.settings_service import SettingsService
from app.core.config import get_settings
from app.core.database import get_db
from app.schemas.automation import JobStarted

router = APIRouter(prefix="/shifttrack", tags=["shifttrack"], dependencies=[Depends(current_user)])


@router.get("/config")
def shifttrack_config(db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> dict:
    cfg = get_settings()
    creds = AccountRepository(db).credentials(account_id)
    api_mode = SettingsService(db, cfg, account_id=account_id).api_mode()
    store = api_token_store(cfg, creds) if api_mode else SessionManager(cfg.browser_dir, creds.username if creds else "")
    return {
        "url": cfg.shifttrack_url,
        "configured": bool(creds and creds.configured),
        "username_hint": _hint(creds.username if creds else ""),
        "session_stored": store.exists(),
    }


@router.post("/test-connection", response_model=JobStarted, status_code=202)
def test_connection(bg: BackgroundTasks, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> JobStarted:
    """Alias of POST /automation/login: opens ShiftTrack and verifies we can authenticate."""
    return automation_login(bg, db, account_id)
