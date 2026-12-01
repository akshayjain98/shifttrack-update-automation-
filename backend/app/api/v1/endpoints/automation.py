from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_account, current_user
from app.automation.api_client import api_token_store
from app.automation.session_manager import SessionManager
from app.core.config import get_settings
from app.core.database import account_lock_held, browser_lock_held, get_db
from app.models import ExecutionStatus, ExecutionType
from app.repositories.execution_repository import ExecutionRepository
from app.schemas.automation import AutomationStatus, ExecutionOut, FillRequest, JobStarted, SkipTodayRequest
from app.schemas.update import UpdateOut, VerifyRequest
from app.services.automation_service import AutomationService
from app.services.settings_service import SettingsService
from app.utils.helpers import local_today

router = APIRouter(prefix="/automation", tags=["automation"], dependencies=[Depends(current_user)])


def _start(bg: BackgroundTasks, svc: AutomationService, execution_id: uuid.UUID, message: str) -> JobStarted:
    # BackgroundTasks runs sync callables in a worker thread, so Playwright's sync API is safe here.
    bg.add_task(svc.run_job, execution_id)
    return JobStarted(execution_id=execution_id, status=ExecutionStatus.running, message=message)


@router.post("/login", response_model=JobStarted, status_code=202)
def login(bg: BackgroundTasks, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> JobStarted:
    svc = AutomationService()
    ex = svc.begin(db, ExecutionType.login, account_id=account_id)
    return _start(bg, svc, ex.id, "Logging in to ShiftTrack")


@router.post("/inspect-form", response_model=JobStarted, status_code=202)
def inspect_form(bg: BackgroundTasks, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> JobStarted:
    svc = AutomationService()
    ex = svc.begin(db, ExecutionType.inspect, account_id=account_id)
    return _start(bg, svc, ex.id, "Inspecting the ShiftTrack daily update form")


@router.post("/fill", response_model=JobStarted, status_code=202)
def fill(body: FillRequest, bg: BackgroundTasks, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> JobStarted:
    svc = AutomationService()
    ex = svc.begin(db, ExecutionType.fill, update_id=body.update_id, account_id=account_id)
    return _start(bg, svc, ex.id, "Filling the form for preview (nothing will be submitted)")


@router.post("/submit/{update_id}", response_model=JobStarted, status_code=202)
def submit(update_id: uuid.UUID, bg: BackgroundTasks, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> JobStarted:
    svc = AutomationService()
    ex = svc.begin_submission(db, update_id, account_id=account_id)
    return _start(bg, svc, ex.id, "Submitting the approved update to ShiftTrack")


@router.post("/verify/{update_id}", response_model=UpdateOut)
def verify(update_id: uuid.UUID, body: VerifyRequest, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> UpdateOut:
    """Record the outcome of an uncertain submission after checking ShiftTrack manually."""
    return UpdateOut.model_validate(AutomationService().record_verification(db, update_id, submitted=body.submitted, note=body.note,
                                                                           account_id=account_id))


@router.post("/run", response_model=JobStarted, status_code=202)
def run(bg: BackgroundTasks, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> JobStarted:
    svc = AutomationService()
    ex = svc.begin(db, ExecutionType.run, account_id=account_id)
    return _start(bg, svc, ex.id, "Running today's pipeline")


@router.post("/tracker/check", response_model=JobStarted, status_code=202)
def tracker_check(bg: BackgroundTasks, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> JobStarted:
    """Read-only: log in and read the live ShiftTrack tracker state."""
    svc = AutomationService()
    ex = svc.begin(db, ExecutionType.tracker_check, account_id=account_id)
    return _start(bg, svc, ex.id, "Checking the ShiftTrack tracker")


@router.post("/tracker/start", response_model=JobStarted, status_code=202)
def tracker_start(bg: BackgroundTasks, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> JobStarted:
    """Start the ShiftTrack Time Tracker now (no-op if it is already running)."""
    svc = AutomationService()
    ex = svc.begin(db, ExecutionType.tracker_start, account_id=account_id)
    return _start(bg, svc, ex.id, "Starting the ShiftTrack tracker")


@router.post("/tracker/pause", response_model=JobStarted, status_code=202)
def tracker_pause(bg: BackgroundTasks, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> JobStarted:
    """Pause the ShiftTrack tracker now (a break; API mode only). Break time is not tracked."""
    svc = AutomationService()
    ex = svc.begin(db, ExecutionType.tracker_pause, account_id=account_id)
    return _start(bg, svc, ex.id, "Pausing the ShiftTrack tracker for a break")


@router.post("/tracker/resume", response_model=JobStarted, status_code=202)
def tracker_resume(bg: BackgroundTasks, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> JobStarted:
    """Resume the paused ShiftTrack tracker now."""
    svc = AutomationService()
    ex = svc.begin(db, ExecutionType.tracker_resume, account_id=account_id)
    return _start(bg, svc, ex.id, "Resuming the ShiftTrack tracker")


@router.post("/tracker/skip-today")
def skip_today(body: SkipTodayRequest, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> dict:
    """Leave / holiday: no automatic start or end today."""
    s = SettingsService(db, account_id=account_id)
    d = local_today()
    if body.skip:
        s.set_day_override(d, False, False)
    else:
        s.set_day_override(d, None, None)
        if d.isoformat() in s.skip_dates():
            s.update({"tracker_skip_dates": [x for x in s.skip_dates() if x != d.isoformat()]})
    db.commit()
    today = d.isoformat()
    return {"date": today, "skipped": body.skip}


@router.post("/clear-session")
def clear_session(db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> dict:
    AutomationService().clear_browser_session(db, account_id)
    return {"ok": True}


@router.get("/status", response_model=AutomationStatus)
def automation_status(db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> AutomationStatus:
    cfg = get_settings()
    settings = SettingsService(db, cfg, account_id=account_id)
    repo = ExecutionRepository(db, account_id)
    running = repo.running()
    creds = settings.accounts.credentials(account_id)
    if settings.api_mode():
        session_stored = api_token_store(cfg, creds).exists()
        busy = bool(running) or browser_lock_held() or (account_id is not None and account_lock_held(account_id))
    else:
        session_stored = SessionManager(cfg.browser_dir, creds.username if creds else "").exists()
        busy = bool(running) or browser_lock_held()

    connection, checked_at, conn_msg = "unknown", None, None
    items, _ = repo.list(limit=30)
    for ex in items:
        login_ok = (ex.details or {}).get("login_ok")
        if ex.execution_status == ExecutionStatus.manual_intervention_required:
            connection, checked_at, conn_msg = "manual_intervention_required", ex.completed_at, ex.error_message
            break
        if login_ok is True:
            connection, checked_at = "connected", ex.completed_at
            break
        if login_ok is False:
            connection, checked_at, conn_msg = "auth_failed", ex.completed_at, ex.error_message
            break

    state = settings.scheduler_state()
    hb = state.get("heartbeat")
    alive = False
    if hb:
        try:
            alive = datetime.now(timezone.utc) - datetime.fromisoformat(hb) < timedelta(minutes=3)
        except ValueError:
            alive = False
    plan = settings.tracker_plan()
    if plan.get("date") != local_today().isoformat():
        plan = {}

    return AutomationStatus(
        busy=busy,
        running_execution=ExecutionOut.model_validate(running[0]) if running else None,
        shifttrack_configured=bool(creds and creds.configured),
        connection=connection,
        connection_checked_at=checked_at,
        connection_message=conn_msg,
        session_stored=session_stored,
        auto_submit_env=cfg.auto_submit,
        auto_submit_effective=settings.auto_submit_effective(),
        mapping_verified=settings.mapping_verified(),
        shifttrack_mode=settings.shifttrack_mode(),
        api_verified=settings.api_verified(),
        automation_enabled=settings.automation_enabled(),
        workday_today=settings.is_workday(local_today()),
        start_window=settings.start_window(),
        end_window=settings.end_window(),
        min_work_minutes=settings.required_work_minutes(),
        base_min_work_minutes=settings.min_work_minutes(),
        break_enabled=settings.break_enabled(),
        break_window=settings.break_window(),
        break_minutes=settings.break_minutes(),
        timezone=cfg.app_timezone,
        tracker=settings.tracker_state(),
        plan=plan,
        next_scheduled_run=state.get("next_run") if settings.automation_enabled() else None,
        scheduler_heartbeat=hb,
        scheduler_alive=alive,
    )
