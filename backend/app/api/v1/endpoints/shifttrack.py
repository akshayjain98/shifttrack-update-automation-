"""ShiftTrack connection information (never exposes credentials or cookies)."""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.api.v1.endpoints.automation import login as automation_login
from app.api.v1.endpoints.settings import _hint
from app.automation.session_manager import SessionManager
from app.core.config import get_settings
from app.core.database import get_db
from app.schemas.automation import JobStarted

router = APIRouter(prefix="/shifttrack", tags=["shifttrack"], dependencies=[Depends(current_user)])


@router.get("/config")
def shifttrack_config() -> dict:
    cfg = get_settings()
    return {
        "url": cfg.shifttrack_url,
        "configured": cfg.shifttrack_configured,
        "username_hint": _hint(cfg.shifttrack_username),
        "session_stored": SessionManager(cfg.browser_dir, cfg.shifttrack_username).exists(),
    }


@router.post("/test-connection", response_model=JobStarted, status_code=202)
def test_connection(bg: BackgroundTasks, db: Session = Depends(get_db)) -> JobStarted:
    """Alias of POST /automation/login: opens ShiftTrack and verifies we can authenticate."""
    return automation_login(bg, db)
