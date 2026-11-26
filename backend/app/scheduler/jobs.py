from __future__ import annotations

import logging
import uuid

from app.core.database import db_session
from app.models import AutomationExecution, ExecutionType
from app.services.automation_service import AutomationService
from app.services.automation_service_errors import ConflictError

log = logging.getLogger(__name__)


def run_execution(ex_type: ExecutionType, svc: AutomationService | None = None) -> AutomationExecution | None:
    """Create an execution (fails fast if another browser job is running) and run it synchronously."""
    svc = svc or AutomationService()
    with db_session() as db:
        try:
            ex = svc.begin(db, ex_type, trigger="scheduler")
        except ConflictError as exc:
            log.warning("Scheduled %s skipped: %s", ex_type.value, exc)
            return None
        execution_id: uuid.UUID = ex.id
    svc.run_job(execution_id)
    with db_session() as db:
        return db.get(AutomationExecution, execution_id)


def start_tracker_job(svc: AutomationService | None = None) -> AutomationExecution | None:
    return run_execution(ExecutionType.tracker_start, svc)


def end_session_job(svc: AutomationService | None = None) -> AutomationExecution | None:
    """Daily update + End Session (only when >= minimum work time is tracked)."""
    return run_execution(ExecutionType.scheduled, svc)
