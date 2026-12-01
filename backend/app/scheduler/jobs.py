from __future__ import annotations

import logging
import uuid

from app.core.database import db_session
from app.models import AutomationExecution, ExecutionType
from app.services.automation_service import AutomationService
from app.services.automation_service_errors import ConflictError

log = logging.getLogger(__name__)


def run_execution(ex_type: ExecutionType, svc: AutomationService | None = None, *,
                  account_id: uuid.UUID | None = None) -> AutomationExecution | None:
    """Create an execution (fails fast if a job is already running for the account) and run it synchronously."""
    svc = svc or AutomationService()
    with db_session() as db:
        try:
            ex = svc.begin(db, ex_type, trigger="scheduler", account_id=account_id)
        except ConflictError as exc:
            log.warning("Scheduled %s skipped (account %s): %s", ex_type.value, str(account_id)[:8], exc)
            return None
        execution_id: uuid.UUID = ex.id
    svc.run_job(execution_id)
    with db_session() as db:
        return db.get(AutomationExecution, execution_id)


def start_tracker_job(svc: AutomationService | None = None, *,
                      account_id: uuid.UUID | None = None) -> AutomationExecution | None:
    return run_execution(ExecutionType.tracker_start, svc, account_id=account_id)


def end_session_job(svc: AutomationService | None = None, *,
                    account_id: uuid.UUID | None = None) -> AutomationExecution | None:
    """Daily update + End Session (only when >= minimum work time is tracked)."""
    return run_execution(ExecutionType.scheduled, svc, account_id=account_id)


def pause_tracker_job(svc: AutomationService | None = None, *,
                      account_id: uuid.UUID | None = None) -> AutomationExecution | None:
    """Pause the tracker for the daily break."""
    return run_execution(ExecutionType.tracker_pause, svc, account_id=account_id)


def resume_tracker_job(svc: AutomationService | None = None, *,
                       account_id: uuid.UUID | None = None) -> AutomationExecution | None:
    """Resume the tracker after the daily break."""
    return run_execution(ExecutionType.tracker_resume, svc, account_id=account_id)
