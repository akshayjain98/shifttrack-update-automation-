from __future__ import annotations

import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import AutomationExecution, ExecutionStatus, ExecutionType
from app.repositories.account_repository import resolve_account_id
from app.repositories.execution_repository import ExecutionRepository
from app.schemas.automation import ExecutionDetail
from app.utils.helpers import truncate


class HistoryService:
    def __init__(self, db: Session, account_id: uuid.UUID | None = None):
        self.db = db
        self.repo = ExecutionRepository(db, resolve_account_id(db, account_id))

    @staticmethod
    def to_detail(ex: AutomationExecution, *, include_details: bool = True) -> ExecutionDetail:
        out = ExecutionDetail.model_validate(
            {**{c: getattr(ex, c) for c in ExecutionDetail.model_fields if hasattr(ex, c) and c != "details"},
             "details": (ex.details or {}) if include_details else {k: v for k, v in (ex.details or {}).items() if k in ("screenshots", "login_ok")}}
        )
        if ex.daily_update is not None:
            out.update_date = ex.daily_update.update_date.isoformat()
            out.update_summary = truncate(ex.daily_update.final_content or ex.daily_update.today_plan, 140)
        return out

    def list(self, *, limit: int, offset: int, update_id: uuid.UUID | None, execution_type: ExecutionType | None,
             status: ExecutionStatus | None) -> tuple[list[ExecutionDetail], int]:
        items, total = self.repo.list(limit=limit, offset=offset, daily_update_id=update_id,
                                      execution_type=execution_type, status=status)
        return [self.to_detail(i, include_details=False) for i in items], total

    def get(self, execution_id: uuid.UUID) -> ExecutionDetail:
        ex = self.repo.get(execution_id)
        if ex is None:
            raise LookupError("Execution not found")
        return self.to_detail(ex)

    def screenshot_file(self, execution_id: uuid.UUID, name: str | None) -> Path:
        ex = self.repo.get(execution_id)
        if ex is None:
            raise LookupError("Execution not found")
        names = list((ex.details or {}).get("screenshots") or [])
        target = name or ex.screenshot_path
        if not target or target not in names + [ex.screenshot_path]:
            raise LookupError("Screenshot not found")
        base = get_settings().screenshots_dir.resolve()
        path = (base / target).resolve()
        if base not in path.parents or not path.is_file():  # path traversal guard
            raise LookupError("Screenshot not found")
        return path
